import hashlib
import html
import json
import mimetypes
import os
import re
import time
import urllib.error
import urllib.request
from importlib import metadata, resources

from werkzeug import exceptions as werkexc
from werkzeug import routing, wrappers
from werkzeug.utils import cached_property
import jinja2
from docutils import core as docutilscore

from clue.relmgr import utils, pypi

__version__ = metadata.version('ClueReleaseManager')


# Responses werkzeug builds itself are kept byte-identical to werkzeug 0.4,
# the version 2.3 ran.

# werkzeug >= 2 answers redirects with 308; clients have always seen 301
routing.RequestRedirect.code = 301
# the 404 page renders this unescaped; keep werkzeug 0.4's wording
werkexc.NotFound.description = (
    '<p>The requested URL was not found on the server.</p>'
    '<p>If you entered the URL manually please check your spelling '
    'and try again.</p>')
werkexc.BadRequest.description = (
    '<p>The browser (or proxy) sent a request that this server could '
    'not understand.</p>')
# werkzeug 0.4 sent no Content-Length; wsgiref adds one where it can
wrappers.Response.automatically_set_content_length = False


def _exc_body(self, environ=None, scope=None):
    return ('<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 3.2 Final//EN">\n'
            '<title>%(code)s %(name)s</title>\n'
            '<h1>%(name)s</h1>\n'
            '%(description)s\n') % {
        'code': self.code,
        'name': html.escape(self.name, quote=False),
        'description': self.get_description(environ)}


def _exc_headers(self, environ=None, scope=None):
    return [('Content-Type', 'text/html')]


def _405_headers(self, environ=None, scope=None):
    headers = _exc_headers(self)
    if self.valid_methods:
        # only '/' restricts methods: its rules are POST, then GET
        methods = sorted(self.valid_methods, reverse=True)
        headers.append(('Allow', ', '.join(methods)))
    return headers


def _redirect_response(self, environ=None, scope=None):
    location = html.escape(self.new_url, quote=False)
    res = wrappers.Response(
        '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 3.2 Final//EN">\n'
        '<title>Redirecting...</title>\n'
        '<h1>Redirecting...</h1>\n'
        '<p>You should be redirected automatically to target URL: '
        '<a href="%s">%s</a>.  If not click the link.' % (location, location),
        301, mimetype='text/html')
    res.headers['Location'] = self.new_url
    return res


werkexc.HTTPException.get_body = _exc_body
werkexc.HTTPException.get_headers = _exc_headers
werkexc.MethodNotAllowed.get_headers = _405_headers
werkexc.HTTPException.get_description = \
    lambda self, environ=None, scope=None: self.description
werkexc.MethodNotAllowed.get_description = \
    lambda self, environ=None, scope=None: (
        '<p>The method %s is not allowed for the requested URL.</p>'
        % html.escape((environ or {}).get('REQUEST_METHOD', 'GET'),
                      quote=False))
routing.RequestRedirect.get_response = _redirect_response



class Request(wrappers.Request):
    # werkzeug 3.1 caps form fields at 500kB; werkzeug 0.4 had no limit
    # (long_description is sent as a form field on upload)
    max_form_memory_size = None


Response = wrappers.Response


template_loader = jinja2.Environment(
    loader=jinja2.PackageLoader('clue.relmgr', 'templates'))


def format_datetime(dt, show_time=True):
    if dt is None:
        return 'N/A'

    dateformat = '%b-%d-%Y'
    timeformat = '%I:%M%p'
    dtformat = dateformat + ' ' + timeformat

    if hasattr(dt, 'hour') and hasattr(dt, 'year') and show_time:
        return dt.strftime(dtformat)
    if hasattr(dt, 'hour') and show_time:
        return dt.strftime(timeformat)
    if hasattr(dt, 'year'):
        return dt.strftime(dateformat)

    return 'N/A'

template_loader.globals['format_datetime'] = format_datetime


class CommonError(Exception):
    pass


class NoSuchDistroError(werkexc.NotFound, CommonError):

    def __init__(self, distro_id):
        self.distro_id = distro_id
        super(NoSuchDistroError, self).__init__(u'No such distro "%s"'
                                                % distro_id)


class AbstractPyPiApp(object):
    """An app that uses a pypi instance.

      >>> a = AbstractPyPiApp(None)
      >>> holder = []
      >>> def start(status, y, holder=holder):
      ...     holder[:] = [status, y]
      >>> environ = {'SERVER_NAME': 'foo.com', 'wsgi.url_scheme': 'http',
      ...            'SERVER_PORT': '8080', 'REQUEST_METHOD': 'GET'}
      >>> r = a(environ, start)
      Traceback (most recent call last):
      NotImplementedError: Please provide urlmap

      >>> a.urlmap = routing.Map(merge_slashes=False)
      >>> r = a(environ, start)
      >>> holder[0]
      '404 NOT FOUND'
    """

    logger = utils.logger
    urlmap = None
    templates = template_loader

    def __init__(self, pypi):
        self.pypi = pypi

    def __call__(self, environ, start_response):
        if self.urlmap is None:
            raise NotImplementedError('Please provide urlmap')

        urls = self.urlmap.bind_to_environ(environ)
        self.logger.debug(self.__class__.__name__+': handling request')
        res = None
        try:
            endpoint, kwargs = urls.match()

            res = getattr(self, 'subapp_'+endpoint, None)
            if res is not None:
                utils.pop_path(environ)
                return res(environ, start_response)

            res = getattr(self, 'app_'+endpoint, None)
            if res is not None:
                return res(environ, start_response)

            attr = getattr(self, 'respond_'+endpoint, None)
            if attr is not None:
                res = attr(Request(environ), **kwargs)
                return res(environ, start_response)

        except werkexc.NotFound as exc:
            tmpl = self.templates.get_template('404.html')
            req = Request(environ)
            res = Response(tmpl.render(exc=exc,
                                                url_root=req.url_root,
                                                version=__version__),
                                    content_type='text/html; charset=UTF-8',
                                    status=404)
            return res(environ, start_response)
        except werkexc.HTTPException as exc:
            return exc(environ, start_response)

        res = Response(Request(environ).path, status=404)
        return res(environ, start_response)

    def globs(self, environ, **extra):
        req = Request(environ)
        all = {'url_root': req.url_root}
        if environ.get('REMOTE_USER', False):
            all['remote_user'] = environ['REMOTE_USER']

        all.update(extra)
        return all


class SimpleIndexApp(AbstractPyPiApp):
    """Represents one index in the pypi server.

      >>> from clue.relmgr.pypi import SimplePyPi
      >>> s = SimpleIndexApp(SimplePyPi())
      >>> [x for x in s.respond_index(None).response]
      ['<html><body><ul>', '</ul></body></html>']
    """

    urlmap = routing.Map(merge_slashes=False)
    urlmap.add(routing.Rule('/', endpoint='index'))
    urlmap.add(routing.Rule('/<distro_id>/', endpoint='distro'))

    def __init__(self, pypi, backup_pypis=[]):
        super(SimpleIndexApp, self).__init__(pypi)
        self.backup_pypis = backup_pypis

    @utils.respond
    def respond_index(self, req):
        yield u'<html><body><ul>'

        for distro in self.pypi.get_distros():
            yield u'<li><a href="%s/">%s</a></li>' % (distro.distro_id,
                                                      distro.name)
        yield u'</ul></body></html>'

    def find_distro(self, name):
        """The distro named name, as pip asks for it: PEP 503 normalized
        (eea-cache for eea.cache)."""
        distro = self.pypi.get_distro(utils.make_distro_id(name))
        if distro is not None:
            return distro
        normalized = re.sub(r'[-_.]+', '-', name).lower()
        for distro in self.pypi.get_distros():
            if re.sub(r'[-_.]+', '-', distro.distro_id) == normalized:
                return distro
        if self.backup_pypis:
            fetched = try_to_update(self.pypi, name, self.backup_pypis)
            if fetched:
                return self.pypi.get_distro(fetched)
        return None

    def respond_distro(self, req, distro_id):
        distro = self.find_distro(distro_id)
        if distro is None:
            raise NoSuchDistroError(distro_id)
        distro_id = distro.distro_id

        res = [u'<html><body><ul>\n']
        for fname in self.pypi.get_files(distro_id):
            base = os.path.basename(fname)
            url = '../../d/'+distro_id+'/f/'+base
            res.append(u'<li><a href="%s">%s</a></li>\n' % (url, base))
        res.append(u'</ul></body></html>')
        return Response(res, content_type='text/html; charset=UTF-8')


def _get_remote_info(pypi, distro_id, pypi_url):
    """Metadata and files of the latest release, from a PyPI-style JSON API
    (pypi_url: https://pypi.org/pypi). PyPI has disabled the XML-RPC
    search this used."""
    url = '%s/%s/json' % (pypi_url.rstrip('/'), distro_id)
    try:
        with urllib.request.urlopen(url, timeout=60) as f:
            info = json.load(f)
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return None
        raise

    kwargs = dict(info['info'])
    name = kwargs['name']
    urls = [(kwargs['version'], x) for x in info['urls']]
    if kwargs.get('classifiers'):
        kwargs['classifiers'] = \
            u'\n'.join(kwargs['classifiers'])

    return (name, kwargs, urls)


def try_to_update(pypi, distro_id, backup_pypis):
    """Copy distro_id from the first backup index that has it; returns the
    id it is stored under here, or None."""
    for pypi_url in backup_pypis:
        info = _get_remote_info(pypi, distro_id, pypi_url)
        if info:
            name, kwargs, urls = info

            pypi.update_metadata(**kwargs)

            for rel, urldict in urls:
                content = utils.UrlContent(urldict['url'], urldict['filename'])
                pypi.upload_files(name, content)

            return utils.make_distro_id(name)

    return None


class PyPiInnerApp(AbstractPyPiApp):
    """WSGI app for serving up pypi functionality.
    """

    urlmap = routing.Map(merge_slashes=False)
    urlmap.add(routing.Rule('/', methods=['POST'], endpoint='pypi_action'))
    _index = routing.Rule('/', methods=['GET'], endpoint='index')
    _index.methods.discard('HEAD')  # werkzeug 0.4 GET rules didn't take HEAD
    urlmap.add(_index)
    urlmap.add(routing.Rule('/login', endpoint='login'))
    urlmap.add(routing.Rule('/logout', endpoint='logout'))
    urlmap.add(routing.Rule('/simple', redirect_to='simple/'))
    urlmap.add(routing.Rule('/simple/', endpoint='egg_index'))
    urlmap.add(routing.Rule('/simple/<distro_id>/', endpoint='simple'))
    urlmap.add(routing.Rule('/favicon.ico', endpoint='special_static'))
    urlmap.add(routing.Rule('/<distro_id>/', endpoint='redirect_distro'))
    urlmap.add(routing.Rule('/d/<distro_id>/', endpoint='distro'))
    urlmap.add(routing.Rule('/d/<distro_id>/f/<filename>', endpoint='file'))
    urlmap.add(routing.Rule('/d/<distro_id>/i/<indexname>',
                            endpoint='customindex'))
    urlmap.add(routing.Rule('/search', endpoint='search'))

    def __init__(self, pypi, backup_pypis=[]):
        super(PyPiInnerApp, self).__init__(pypi)
        self.subapp_simple = SimpleIndexApp(pypi, backup_pypis)
        self.backup_pypis = backup_pypis

    def app_special_static(self, environ, start_response):
        env = dict(environ)
        env['PATH_INFO'] = '/static' + env['PATH_INFO']
        return self.top(env, start_response)

    def respond_redirect_distro(self, req, distro_id):
        url = req.url_root
        if not url.endswith('/'):
            url += '/'
        if req.accept_mimetypes.best in ('text/html', 'application/xhtml+xml'):
            url += 'd/'
        else:
            # installers: setuptools sends no Accept, pip prefers its own types
            url += 'simple/'
        url += distro_id + '/'
        raise routing.RequestRedirect(url)

    def respond_file(self, req, distro_id, filename):
        res = Response()
        res.content_type = 'application/octet-stream'
        res.response = open(self.pypi.get_file(distro_id,
                                               filename), 'rb')
        return res

    def respond_customindex(self, req, distro_id, indexname):
        if indexname not in self.pypi.get_indexes(distro_id):
            raise werkexc.NotFound(
                u'No index "%s" for distro "%s"' % (indexname, distro_id))
        res = [u'<html><body><ul>']
        for distro, pkgdistro, fname in self.pypi.get_index(distro_id,
                                                            indexname):
            res.append(u'<li><a href="../../%s/f/%s">%s</a></li>'
                       % (distro.distro_id, fname, fname))
        res.append(u'</ul></body></html>')
        return Response(res, content_type='text/html; charset=UTF-8')

    @utils.respond
    def respond_egg_index(self, req):
        yield u'<html><body><ul>'

        for distro in self.pypi.get_distros():
            for fname in self.pypi.get_files(distro.distro_id):
                base = os.path.basename(fname)
                url = '/d/'+distro.distro_id+'/f/'+base
                yield u'<li><a href="%s">%s</a></li>\n' % (url, base)

        yield u'</ul></body></html>'

    @utils.respond
    def respond_index(self, req, distro_id=None):
        tmpl = self.templates.get_template('browser.html')
        latest = self.pypi.get_distros('last_updated desc')
        page_num = req.args.get('page_num', 1, type=int)  # bad: page 1
        page = utils.Page(latest, page_num, 20)
        yield tmpl.render(page=page,
                          latest_changes=page,
                          version=__version__,
                          **self.globs(req.environ))

    @utils.respond
    def respond_search(self, req):
        s = req.values.get('s', '')
        tmpl = self.templates.get_template('search.html')
        results = self.pypi.search(s)
        page_num = req.args.get('page_num', 1, type=int)  # bad: page 1
        page = utils.Page(results, page_num, 20)
        yield tmpl.render(s=s,
                          items=page,
                          page=page,
                          version=__version__,
                          **self.globs(req.environ))

    @utils.respond
    def respond_distro(self, req, distro_id=None):
        distro = self.pypi.get_distro(distro_id)
        if distro is None:
            fetched = None
            if self.backup_pypis:
                fetched = try_to_update(self.pypi, distro_id,
                                        self.backup_pypis)
            if not fetched:
                raise NoSuchDistroError(distro_id)
            if fetched != distro_id:
                raise routing.RequestRedirect(
                    '%sd/%s/' % (req.url_root, fetched))

        tmpl = self.templates.get_template('distro.html')
        url_root = req.url_root

        indexes = []
        for x in self.pypi.get_indexes(distro_id):
            indexes.append({'indexname': x,
                            'url': 'i/'+x})

        files = self.pypi.get_files(distro_id)

        kwargs = self.globs(req.environ,
                            distro=self.pypi.get_distro(distro_id),
                            indexes=indexes,
                            files=[
                                {'filename': os.path.basename(x),
                                 'url': '%sd/%s/f/%s' % (url_root,
                                                         distro_id,
                                                         os.path.basename(x))}
                                   for x in files],
                            url_root=url_root,
                            rst=self.rst_format)
        return tmpl.render(version=__version__, **kwargs)

    def rst_format(self, s):
        published = docutilscore.publish_parts(
            s or '', settings_overrides={'halt_level': 10},
            writer_name='html')
        return '<div class="rst">'+published['html_body']+'</div>'

    def __call__(self, environ, start_response):
        pypi.active_info.username = environ.get('REMOTE_USER', None)
        self.logger.debug('Handling request as: %s'
                          % pypi.active_info.username)
        return super(PyPiInnerApp, self).__call__(environ, start_response)

    def respond_login(self, req):
        remote_user = req.environ.get('REMOTE_USER', None)
        if remote_user:
            raise routing.RequestRedirect(req.url_root)

        return Response('Unauthorized', status=401)

    def respond_logout(self, req):
        return Response('Unauthorized', status=401)

    def respond_pypi_action(self, req):
        #remote_user = req.environ.get('REMOTE_USER', None)
        #if not remote_user:
        #    res = Response('Unauthorized', status=401)
        #    return res

        params = req.values.to_dict()
        params.update(req.files)
        action = params.pop(':action')

        try:
            self.pypi.perform_action(action, **params)
            res = Response(content_type='text/plain; charset=UTF-8')
            res.set_data('OK')
        except pypi.SecurityError as err:
            res = Response('Forbidden', 403)
            res.set_data(str(err))
        except pypi.PyPiError as err:
            res = Response('Forbidden', 403)
            res.set_data(str(err))

        return res


class VirtualHostMiddleware(object):
    """Simple prefix based virtual-host-fixing middleware.

      >>> vh = VirtualHostMiddleware('http://somehost.com/foo',
      ...                            lambda x, y: None)
      >>> env = {}
      >>> vh(env, None)
      >>> env['HTTP_HOST']
      'somehost.com'
      >>> env['SERVER_NAME']
      'somehost.com'
      >>> env['SCRIPT_NAME']
      '/foo/'
    """

    def __init__(self, baseurl, app, logger=utils.logger):
        self.baseurl = baseurl
        self.app = app
        self.logger = logger

    def __call__(self, environ, start_response):
        if not self.baseurl:
            return self.app(environ, start_response)

        req = Request(environ)
        script_name = new_script_name = environ.get('SCRIPT_NAME', '')
        http_host = new_http_host = environ.get('HTTP_HOST', '')

        if self.baseurl.startswith('/'):
            new_script_name = self.baseurl
        else:
            parts = self.baseurl.split('/')
            new_script_name = '/'.join(parts[3:]) + script_name
            new_http_host = parts[2]
        if not new_script_name.startswith('/'):
            new_script_name = '/' + new_script_name
        if not new_script_name.endswith('/'):
            new_script_name += '/'

        environ['SCRIPT_NAME'] = new_script_name
        environ['HTTP_HOST'] = environ['SERVER_NAME'] = new_http_host

        self.logger.debug('Fixed script_name to be: %s'
                          % new_script_name)
        self.logger.debug('Fixing host to be: %s'
                          % new_http_host)

        return self.app(environ, start_response)


class StaticMiddleware(object):
    """werkzeug 0.4's SharedDataMiddleware, for the package's static/ dir.

      >>> app = StaticMiddleware(lambda e, s: ['app'])
      >>> def start(status, headers):
      ...     print(status, sorted(k for k, v in headers))
      >>> r = app({'PATH_INFO': '/static/../cluerelmgr.css'}, start)
      200 OK ['Cache-Control', 'Content-Length', 'Content-Type', 'ETag', 'Expires']
      >>> etag = hashlib.md5(r[0]).hexdigest()
      >>> app({'PATH_INFO': '/static/cluerelmgr.css',
      ...      'HTTP_IF_NONE_MATCH': '"%s"' % etag}, start)
      304 Not Modified ['Cache-Control', 'ETag']
      []
      >>> app({'PATH_INFO': '/static/nope.css'}, start)
      ['app']
    """

    etag_re = re.compile(r'([Ww]/)?(?:"(.*?)"|(.*?))(?:\s*,\s*|$)')
    entity_headers = ('expires', 'content-type', 'content-length')

    def __init__(self, app, prefix='/static/'):
        self.app = app
        self.prefix = prefix
        self.root = resources.files('clue.relmgr') / 'static'

    def etag_matches(self, header, etag):
        pos = 0
        while header and pos < len(header):
            match = self.etag_re.match(header, pos)
            if match is None:
                break
            weak, quoted, raw = match.groups()
            if raw == '*':
                return True
            if not weak and (quoted or raw) == etag:
                return True
            pos = match.end()
        return False

    def __call__(self, environ, start_response):
        parts = environ.get('PATH_INFO', '').strip('/').split('/')
        path = '/'.join([''] + [x for x in parts if x and x != '..'])
        target = None
        if path.startswith(self.prefix):
            target = self.root.joinpath(*path[len(self.prefix):].split('/'))
        if target is None or not target.is_file():
            return self.app(environ, start_response)

        mime_type = mimetypes.guess_type(target.name)[0] or 'text/plain'
        expiry = time.asctime(time.gmtime(time.time() + 3600))
        data = target.read_bytes()
        etag = hashlib.md5(data).hexdigest()
        headers = [('Cache-Control', 'public'),
                   ('Expires', expiry), ('ETag', etag)]
        if self.etag_matches(environ.get('HTTP_IF_NONE_MATCH'), etag):
            headers = [(k, v) for k, v in headers
                       if k.lower() not in self.entity_headers]
            start_response('304 Not Modified', headers)
            return []
        headers += [('Content-Type', mime_type),
                    ('Content-Length', str(len(data)))]
        start_response('200 OK', headers)
        return [data]


class PyPiApp(object):
    """The main pypi app that is wrapped properly according to
    configuration.  Also ensures the current user info is
    setup.

      >>> app = PyPiApp(None)
    """

    pypi_factory = staticmethod(pypi.PyPi)

    def __init__(self,
                 basefiledir,
                 baseurl=None,
                 security_config=None,
                 sqluri='sqlite:///cluerelmgr.db',
                 self_register=False,
                 backup_pypis=[],
                 logger=utils.logger,
                 securelogger=utils.securelogger):
        self.logger = logger
        self.securelogger = securelogger
        self.basefiledir = basefiledir
        self.baseurl = baseurl
        self.security_config = security_config
        self.sqluri = sqluri
        self.self_register = self_register
        self.backup_pypis = backup_pypis

    @cached_property
    def pypi(self):
        return self.pypi_factory(self.basefiledir,
                                 self.sqluri,
                                 self.self_register)

    @cached_property
    def app(self):
        innerapp = PyPiInnerApp(pypi=self.pypi, backup_pypis=self.backup_pypis)
        innerapp.logger = self.logger

        #if self.security_config is None:
        #    identifiers = [('basicauth', basicauth.BasicAuthPlugin('pypi'))]

        #    def factory(engine=self.pypi.engine):
        #        return engine.raw_connection()

        #    authenticators = [('sqlauth', sql.SQLAuthenticatorPlugin
        #        ('SELECT username, password FROM users WHERE username=:login',
        #         factory,
        #         None))]
        #    challengers = identifiers
        #    mdproviders = []
        #else:
        #    parser = whoconfig.WhoConfig(os.getcwd())
        #    parser.parse(open(self.security_config))
        #    identifiers = parser.identifiers
        #    authenticators = parser.authenticators
        #    challengers = parser.challengers
        #    mdproviders = parser.mdproviders

        #app = whomiddleware.PluggableAuthenticationMiddleware(
        #    innerapp,
        #    identifiers,
        #    authenticators,
        #    challengers,
        #    mdproviders,
        #    classifiers.default_request_classifier,
        #    classifiers.default_challenge_decider,
        #    log_stream = self.securelogger,
        #    log_level = self.securelogger.getEffectiveLevel(),
        #    )

        app = innerapp
        if self.baseurl:
            app = VirtualHostMiddleware(self.baseurl, app)

        # we want as minimal checks as possible for static data
        # -- no security, no vh, etc
        app = StaticMiddleware(app)
        innerapp.top = app

        return app

    def __call__(self, environ, start_response):
        return self.app(environ, start_response)


def make_app(global_conf, *args, **kwargs):
    return PyPiApp(*args, **kwargs)
