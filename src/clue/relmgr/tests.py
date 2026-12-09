import io
import os
import shutil
import unittest
import doctest
import logging
from clue.relmgr import utils
import sqlalchemy as sa
from sqlalchemy import orm
import tempfile


def setup_sql(test):
    from clue.relmgr.model import metadata

    unused, tmpfile = tempfile.mkstemp()
    engine = sa.create_engine('sqlite:///'+tmpfile)
    metadata.create_all(engine)
    sessionmaker = orm.sessionmaker(bind=engine)
    test.globs['sessionmaker'] = sessionmaker
    test.globs['dbfile'] = tmpfile


def teardown_sql(test):
    os.remove(test.globs['dbfile'])


class Content(utils.AbstractContent):

    def __init__(self, filename):
        self.filename = filename
        self._stream = None

    def setup_stream(self):
        return io.BytesIO(b'x')


def upload_strips_path():
    from clue.relmgr import pypi

    tmp = tempfile.mkdtemp()
    try:
        files = os.path.join(tmp, 'files')
        p = pypi.PyPi(files, 'sqlite:///' + os.path.join(tmp, 'db'))
        p.update_metadata('foo')
        p.upload_files('foo', Content('../../../evil.egg'))
        assert os.listdir(os.path.join(files, 'f', 'foo')) == ['evil.egg']
        assert sorted(os.listdir(tmp)) == ['db', 'files']
    finally:
        shutil.rmtree(tmp)


def upload_sets_metadata():
    """twine: an upload creates the distro and updates its metadata; only
    metadata columns are taken from the client."""
    from clue.relmgr import pypi

    tmp = tempfile.mkdtemp()
    try:
        p = pypi.PyPi(os.path.join(tmp, 'files'),
                      'sqlite:///' + os.path.join(tmp, 'db'))
        p.perform_action('file_upload', name='Foo', version='1.0',
                         summary='one', content=Content('Foo-1.0.tar.gz'),
                         owner='mallory', distro_id='bar', filetype='sdist')
        d = p.get_distro('foo')
        assert (d.name, d.version, d.summary, d.owner) == \
            ('Foo', '1.0', 'one', 'eea'), vars(d)
        assert p.get_distro('bar') is None
        p.perform_action('file_upload', name='Foo', version='2.0',
                         summary='two', content=Content('Foo-2.0.tar.gz'))
        d = p.get_distro('foo')
        assert (d.version, d.summary) == ('2.0', 'two')
        assert len(p.get_files('foo')) == 2
        # no metadata sent (curl, cluerelmgr-admin addfile): left alone
        p.upload_files('Foo', Content('Foo-3.0.tar.gz'))
        assert p.get_distro('foo').version == '2.0'
    finally:
        shutil.rmtree(tmp)


def make_app(tmp):
    """the WSGI app on an empty repository in tmp, and a test client"""
    from werkzeug.test import Client
    from clue.relmgr import wsgiapp

    app = wsgiapp.PyPiApp(os.path.join(tmp, 'files'),
                          sqluri='sqlite:///' + os.path.join(tmp, 'db'))
    return app.pypi, Client(app)


def distro_without_keywords():
    tmp = tempfile.mkdtemp()
    try:
        p, client = make_app(tmp)
        p.update_metadata('foo', summary='s')
        res = client.get('/d/foo/')
        assert res.status_code == 200, res.status
        assert b'<h1>foo</h1>' in res.data
    finally:
        shutil.rmtree(tmp)


def files_skip_directories():
    tmp = tempfile.mkdtemp()
    try:
        p, client = make_app(tmp)
        p.upload_files('foo', Content('foo-1.0.tar.gz'))
        os.makedirs(os.path.join(tmp, 'files', 'f', 'foo', 'foo-1.0'))
        assert [os.path.basename(x) for x in p.get_files('foo')] == \
            ['foo-1.0.tar.gz']
        assert b'foo-1.0"' not in client.get('/simple/').data
    finally:
        shutil.rmtree(tmp)


def custom_index():
    tmp = tempfile.mkdtemp()
    try:
        p, client = make_app(tmp)
        p.update_metadata('foo')
        p.upload_files('my_pkg', Content('my_pkg-0.1.tar.gz'))
        p.index_manager.add_index_item('foo', 'ix', 'my_pkg', '0.1')
        res = client.get('/d/foo/i/ix')
        assert res.status_code == 200, res.status
        assert res.data == (b'<html><body><ul><li><a href="../../my_pkg/f/'
                            b'my_pkg-0.1.tar.gz">my_pkg-0.1.tar.gz</a></li>'
                            b'</ul></body></html>'), res.data
        assert client.get('/d/foo/i/nope').status_code == 404
    finally:
        shutil.rmtree(tmp)


def simple_distro_index():
    """pip --index-url .../simple/: one page per distro, PEP 503 names"""
    tmp = tempfile.mkdtemp()
    try:
        p, client = make_app(tmp)
        p.upload_files('eea.Foo_bar', Content('eea.Foo_bar-1.0.tar.gz'))
        page = (b'<html><body><ul>\n<li><a href="../../d/eea.foo_bar/f/'
                b'eea.Foo_bar-1.0.tar.gz">eea.Foo_bar-1.0.tar.gz</a></li>\n'
                b'</ul></body></html>')
        for path in ('/simple/eea.foo_bar/', '/simple/eea-foo-bar/'):
            res = client.get(path)
            assert (res.status_code, res.data) == (200, page), res.data
        assert client.get('/simple/nope/').status_code == 404
        res = client.get('/simple/eea-foo-bar')
        assert res.status_code == 301
        res = client.get('/eea.foo_bar/')
        assert res.headers['Location'] == \
            'http://localhost/simple/eea.foo_bar/'
    finally:
        shutil.rmtree(tmp)


def distro_redirect_by_accept():
    tmp = tempfile.mkdtemp()
    try:
        p, client = make_app(tmp)
        browsers = ['text/html',
                    'text/html,application/xhtml+xml,application/xml;q=0.9,'
                    '*/*;q=0.8',
                    'application/xhtml+xml, text/html',
                    'text/html;q=0.9, text/plain;q=0.5']
        installers = [None, '*/*', 'text/plain',
                      'application/vnd.pypi.simple.v1+json, '
                      'application/vnd.pypi.simple.v1+html; q=0.1, '
                      'text/html; q=0.01']
        for accept, where in ([(a, 'd') for a in browsers] +
                              [(a, 'simple') for a in installers]):
            headers = {'Accept': accept} if accept else {}
            res = client.get('/foo/', headers=headers)
            assert res.headers['Location'] == \
                'http://localhost/%s/foo/' % where, (accept, res.headers)
    finally:
        shutil.rmtree(tmp)


def updateuser_roles():
    """cmdtool updateuser: the user's roles go to the user, not to a group
    of the same name"""
    from clue.relmgr import model

    tmp = tempfile.mkdtemp()
    try:
        p, client = make_app(tmp)
        p.security_manager.update_user('u', 'pw', 'u@x', ['manager'])
        p.security_manager.update_user('u', 'pw', 'u@x', ['manager'])
        ses = p.sessionmaker()
        rows = [(r.distro_id, r.username, r.groupname, r.role)
                for r in ses.query(model.SQLRoleMapping)]
        assert rows == [('', 'u', '', 'manager')], rows
    finally:
        shutil.rmtree(tmp)


def sessions_closed():
    """every DB connection is given back when the call returns, without
    waiting for the garbage collector"""
    import gc
    from sqlalchemy import event

    tmp = tempfile.mkdtemp()
    gc.disable()
    try:
        p, client = make_app(tmp)
        checked_out = set()
        event.listen(p.engine, 'checkout',
                     lambda conn, rec, proxy: checked_out.add(id(rec)))
        event.listen(p.engine, 'checkin',
                     lambda conn, rec: checked_out.discard(id(rec)))
        p.perform_action('submit', name='foo', version='1.0')
        p.upload_files('foo', Content('foo-1.0.tar.gz'))
        for path in ('/', '/simple/', '/simple/foo/', '/d/foo/',
                     '/search?s=f'):
            assert client.get(path).status_code == 200, path
        sm, im = p.security_manager, p.index_manager
        sm.update_user('u', 'pw', 'u@x', ['manager'])
        sm.update_group('g', ['reader'])
        sm.update_roles(distro_id='foo', username='u', roles=['owner'])
        sm.update_users_groups('u', ['g'])
        sm.update_users_groups('u', ['g'])
        sm.get_groups('u'), sm.get_roles('u', 'foo', True)
        im.add_index_item('foo', 'ix', 'foo', '1.0')
        im.has_index('foo', 'ix'), im.get_indexes('foo')
        im.del_index_item('foo', 'ix', 'foo')
        im.add_index_item('foo', 'ix', 'foo', '1.0')
        im.remove_index('foo', 'ix')
        assert not checked_out, len(checked_out)
    finally:
        gc.enable()
        shutil.rmtree(tmp)


def backup_pypi():
    """--backup-pypi: unknown distros are fetched from a PyPI JSON API"""
    import http.server
    import json
    import threading
    from werkzeug.test import Client
    from clue.relmgr import wsgiapp

    class FakePyPi(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            base = 'http://127.0.0.1:%d' % self.server.server_port
            pages = {
                '/pypi/Remote-Pkg/json': json.dumps({
                    'info': {'name': 'Remote.Pkg', 'version': '1.0',
                             'summary': 'remote', 'classifiers': ['A', 'B'],
                             'requires_dist': None},
                    'urls': [{'url': base + '/f/remote.pkg-1.0.tar.gz',
                              'filename': 'remote.pkg-1.0.tar.gz'}]}),
                '/f/remote.pkg-1.0.tar.gz': 'tarball'}
            body = pages.get(self.path)
            self.send_response(200 if body else 404)
            self.end_headers()
            self.wfile.write((body or '').encode())

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(('127.0.0.1', 0), FakePyPi)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    tmp = tempfile.mkdtemp()
    try:
        app = wsgiapp.PyPiApp(
            os.path.join(tmp, 'files'),
            sqluri='sqlite:///' + os.path.join(tmp, 'db'),
            backup_pypis=['http://127.0.0.1:%d/pypi/' % server.server_port])
        client = Client(app)
        assert client.get('/d/nope/').status_code == 404
        res = client.get('/d/Remote-Pkg/')
        assert res.headers['Location'] == 'http://localhost/d/remote.pkg/'
        assert client.get('/d/remote.pkg/').status_code == 200
        d = app.pypi.get_distro('remote.pkg')
        assert (d.name, d.version, d.summary, d.classifiers) == \
            ('Remote.Pkg', '1.0', 'remote', 'A\nB')
        res = client.get('/simple/remote-pkg/')
        assert b'remote.pkg-1.0.tar.gz' in res.data, res.data
        path = os.path.join(tmp, 'files', 'r', 'remote.pkg',
                            'remote.pkg-1.0.tar.gz')
        assert open(path).read() == 'tarball'
    finally:
        server.shutdown()
        shutil.rmtree(tmp)


def bad_page_num():
    tmp = tempfile.mkdtemp()
    try:
        p, client = make_app(tmp)
        p.update_metadata('foo')
        for path in ('/', '/search'):
            first = client.get(path).data
            res = client.get(path + '?page_num=x')
            assert (res.status_code, res.data) == (200, first), path
    finally:
        shutil.rmtree(tmp)


def test_suite():
    logging.basicConfig()
    utils.logger.setLevel(logging.ERROR)

    flags = doctest.ELLIPSIS
    suite = unittest.TestSuite()
    suite.addTest(doctest.DocTestSuite('clue.relmgr.model',
                                       setUp=setup_sql,
                                       tearDown=teardown_sql,
                                       optionflags=flags))
    suite.addTest(doctest.DocTestSuite('clue.relmgr.cmdtool',
                                       optionflags=flags))
    suite.addTest(doctest.DocTestSuite('clue.relmgr.pypi',
                                       optionflags=flags))
    suite.addTest(doctest.DocTestSuite('clue.relmgr.wsgiapp',
                                       optionflags=flags))
    suite.addTest(doctest.DocTestSuite('clue.relmgr.utils',
                                       optionflags=flags))

    suite.addTest(unittest.FunctionTestCase(upload_strips_path))
    suite.addTest(unittest.FunctionTestCase(upload_sets_metadata))
    suite.addTest(unittest.FunctionTestCase(distro_without_keywords))
    suite.addTest(unittest.FunctionTestCase(files_skip_directories))
    suite.addTest(unittest.FunctionTestCase(custom_index))
    suite.addTest(unittest.FunctionTestCase(simple_distro_index))
    suite.addTest(unittest.FunctionTestCase(distro_redirect_by_accept))
    suite.addTest(unittest.FunctionTestCase(updateuser_roles))
    suite.addTest(unittest.FunctionTestCase(sessions_closed))
    suite.addTest(unittest.FunctionTestCase(backup_pypi))
    suite.addTest(unittest.FunctionTestCase(bad_page_num))
    return suite


def main():
    runner = unittest.TextTestRunner()
    runner.run(test_suite())


if __name__ == '__main__':
    main()
