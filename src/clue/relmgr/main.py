import logging
import optparse
import os
import socketserver
import sys
from importlib import metadata
from wsgiref import simple_server

from werkzeug._reloader import run_with_reloader
from werkzeug.debug import DebuggedApplication

from clue.relmgr import utils, wsgiapp


class RequestHandler(simple_server.WSGIRequestHandler):
    """werkzeug 0.4's request handler: same request log lines."""

    def log_request(self, code='-', size='-'):
        utils.werklogger.info('%s -- [%s] %s %s', self.client_address[0],
                              self.requestline, code, size)

    def log_error(self, format, *args):
        utils.werklogger.error('Error: %s', format % args)


def serve(host, port, app, processes=1):
    """werkzeug 0.4's run_simple, on the stdlib wsgiref server it used."""
    if processes > 1:
        class server(socketserver.ForkingMixIn, simple_server.WSGIServer):
            max_children = processes - 1
    else:
        server = simple_server.WSGIServer
    srv = server((host, port), RequestHandler)
    srv.set_app(app)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


class Runner(object):
    DEFAULT_HOST = '0.0.0.0'
    DEFAULT_PORT = '8080'
    DEFAULT_BASEFILEDIR = 'files'

    def main(self, args=None, extraargs=None):
        logging.basicConfig()

        parser = optparse.OptionParser()
        parser.add_option('-p', '--port', dest='port',
                          help='Port to listen on, defaults to %s'
                               % self.DEFAULT_PORT,
                          default=self.DEFAULT_PORT)
        parser.add_option('-i', '--interface', dest='host',
                          help='Host to listen on, defaults to %s'
                               % self.DEFAULT_HOST,
                          default=self.DEFAULT_HOST)
        parser.add_option('-b', '--basefiledir', dest='basefiledir',
                          help='Base directory to store uploaded files, ' + \
                               'defaults to %s' % self.DEFAULT_BASEFILEDIR,
                          default=self.DEFAULT_BASEFILEDIR)
        parser.add_option('-d', '--debug', dest='debug',
                          action='store_true',
                          help='Activate debug mode',
                          default=False)
        parser.add_option('--processes', dest='processes', type='int',
                          help='Number of worker processes to fork, '
                               'defaults to 1',
                          default=1)
        parser.add_option('-s', '--self-register', dest='self_register',
                          action='store_true',
                          help='Allow self-registration',
                          default=False)
        parser.add_option('-u', '--baseurl', dest='baseurl',
                          help='The base url used in case of proxying',
                          default=None)
        whodocsurl = ('http://static.repoze.org/whodocs/'
                     '#middleware-configuration-via-config-file')
        parser.add_option('--security-config', dest='security_config',
                          help=('Use a separate configuration file to declare '
                               'the repoze.who config. See %s for details.'
                               % whodocsurl),
                          default=None)
        parser.add_option('--backup-pypi', dest='backup_pypis',
                          action='append',
                          help=('Python indexes to fall back to.  When backup '
                                'index servers are configured they will be '
                                'queried if the user browsing this server has '
                                'the adddistro role and the this server will '
                                'be updated with all metadata and files. '
                                'Give the JSON API base, e.g. '
                                'https://pypi.org/pypi'))

        if args is None:
            args = []
        if extraargs is None:
            extraargs = sys.argv[1:]
        options, args = parser.parse_args(args + extraargs)

        if options.debug:
            utils.logger.setLevel(logging.DEBUG)
            utils.werklogger.setLevel(logging.DEBUG)

        pypiapp = app = wsgiapp.make_app(
            {},
            basefiledir=options.basefiledir,
            baseurl=options.baseurl,
            security_config=options.security_config,
            self_register=options.self_register,
            backup_pypis=options.backup_pypis,
            logger=utils.logger)

        if options.debug:
            app = DebuggedApplication(app, evalex=True)

        if os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
            utils.logger.info('Starting up ClueReleaseManager v%s'
                              % metadata.version('ClueReleaseManager'))
            pypiapp.pypi.setup_model()
            utils.logger.info('Database initialized')

        if os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
            utils.werklogger.info(' * Running on http://%s:%d/',
                                  options.host or '127.0.0.1',
                                  int(options.port))

        def inner():
            serve(options.host, int(options.port), app, options.processes)

        if options.debug:
            run_with_reloader(inner)
        else:
            inner()

main = Runner().main

if __name__ == '__main__':
    main()
