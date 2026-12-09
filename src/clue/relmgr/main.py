import logging
import optparse
import os
import sys
from importlib import metadata

from werkzeug import _internal, serving
from werkzeug.debug import DebuggedApplication
from werkzeug.serving import run_simple

from clue.relmgr import utils, wsgiapp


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
                                'be updated with all metadata and files.'))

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

        _internal._logger = utils.werklogger
        # plain request log lines: werkzeug 3 adds ANSI colours, 0.4 did not
        serving._log_add_style = False

        if os.environ.get('WERKZEUG_RUN_MAIN') != 'true':
            utils.logger.info('Starting up ClueReleaseManager v%s'
                              % metadata.version('ClueReleaseManager'))
            pypiapp.pypi.setup_model()
            utils.logger.info('Database initialized')

        run_simple(options.host,
                   int(options.port),
                   app,
                   use_reloader=options.debug,
                   processes=options.processes)

main = Runner().main

if __name__ == '__main__':
    main()
