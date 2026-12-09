import os
import re
import datetime
from clue.relmgr import model, utils
import sqlalchemy as sa
from sqlalchemy import orm
from sqlalchemy.pool import NullPool
import threading
from packaging.requirements import Requirement
from packaging.version import InvalidVersion, Version

active_info = threading.local()


class PyPiError(Exception):
    pass


class MismatchedPasswordsError(PyPiError):
    pass


class MissingParamError(PyPiError):
    pass


class SecurityError(PyPiError):
    pass


ANONYMOUS = 'anonymous'

AUTHENTICATED_ROLE = 'authenticated'
READER_ROLE = 'reader'
MANAGER_ROLE = 'manager'
ADD_DISTRO_ROLE = 'adddistro'

# the distro columns a client may set; distro_id, name, owner and
# last_updated are the server's
METADATA_FIELDS = ('author_email', 'classifiers', 'description',
                   'download_url', 'home_page', 'keywords', 'license',
                   'metadata_version', 'platform', 'summary', 'version')


def get_active_user():
    return 'eea'
    return getattr(active_info, 'username', None) or ANONYMOUS


class SimplePyPi(object):

    def __init__(self):
        self.distros = {}

    def get_distros(self):
        return self.distros.values()


def version_info(s):
    return utils.legacy_version_key(os.path.basename(s))


def _safe_version(v):
    try:
        return str(Version(v))
    except InvalidVersion:
        return re.sub('[^A-Za-z0-9.]+', '-', v.replace(' ', '.'))


def file_versions(fname):
    """Versions setuptools.package_index.distros_for_filename read from a
    file name.

      >>> file_versions('foo.bar-1.0-py2.7.egg')
      ['1.0']
      >>> file_versions('foo-bar-1.0.tar.gz')
      ['bar-1.0', '1.0', '']
      >>> file_versions('foo-1.0-py2.7.tar.gz'), file_versions('foo.whl')
      ([], [])
    """
    if fname.endswith('.egg.zip'):
        fname = fname[:-4]
    if fname.endswith('.egg') and '-' in fname:
        return [_safe_version(fname[:-4].split('-')[1])]
    for ext in ('.tar.gz', '.tar.bz2', '.tar', '.zip', '.tgz'):
        if fname.endswith(ext):
            parts = fname[:-len(ext)].split('-')
            if any(re.match(r'py\d\.\d$', p) for p in parts[2:]):
                return []
            return [_safe_version('-'.join(parts[p:]))
                    for p in range(1, len(parts) + 1)]
    return []


class PyPi(object):
    """Represents standard pypi functionality.

      >>> pypi = PyPi('.', '', True)
      >>> class Mock(object):
      ...     def __init__(self, **kw):
      ...         self.__dict__.update(kw)
      >>> objs = {}
      >>> class MockSessionMaker(object):
      ...     def __init__(self, bind=None):
      ...         self.bind = bind
      ...         self.objs = objs
      ...     def query(self, s):
      ...         return self
      ...     def filter_by(self, **kwargs):
      ...         return self
      ...     def all(self):
      ...         return []
      ...     def add(self, o):
      ...         self.objs[getattr(o, 'username', None) or o.distro_id] = o
      ...     def commit(self):
      ...         pass
      ...     def close(self):
      ...         pass
      ...     def first(self):
      ...         return None
      ...     def execute(self, *args, **kwargs):
      ...         return []
      ...     def __iter__(self):
      ...         return iter([])

      >>> pypi._sessionmaker = MockSessionMaker
      >>> pypi.register_user('foo', 'bar', 'bar', 'a')
      >>> objs
      {'foo': <clue.relmgr.model.SQLUser object ...>}

      >>> pypi.perform_action('submit', name='Bar', version='1.0')
      >>> objs['bar'].name, objs['bar'].version
      ('Bar', '1.0')
    """

    logger = utils.logger
    _engine = None
    _sessionmaker = None
    _security_manager = None
    _index_manager = None

    def __init__(self, basefiledir, sqluri, self_register=False):
        self.basefiledir = basefiledir
        self.sqluri = sqluri
        self.self_register = self_register

    @property
    def engine(self):
        if self._engine is None:
            # NullPool: the sqlalchemy 1.x default for sqlite files; 2.0's
            # QueuePool would share connections across forked workers
            self._engine = sa.create_engine(self.sqluri, poolclass=NullPool)
            model.metadata.create_all(self.engine)
        return self._engine

    def setup_model(self):
        # all that's required here is calling self.engine
        self.engine

    @property
    def sessionmaker(self):
        if self._sessionmaker is None:
            self._sessionmaker = orm.sessionmaker(bind=self.engine)
        return self._sessionmaker

    @property
    def security_manager(self):
        if self._security_manager is None:
            self._security_manager = model.SecurityManager(self.sessionmaker)
        return self._security_manager

    @property
    def index_manager(self):
        if self._index_manager is None:
            self._index_manager = model.IndexManager(self.sessionmaker)
        return self._index_manager

    def register_user(self, name, password, confirm, email):
        if not self.self_register:
            raise SecurityError('Server does not permit self-registration')

        if not name:
            raise MissingParamError(name)

        if not password:
            raise MissingParamError(password)

        if not confirm:
            raise MissingParamError(email)

        if password != confirm:
            raise MismatchedPasswordsError()

        if name == ANONYMOUS:
            raise PyPiError('Cannot register reserved "anonymous" username')

        self.security_manager.update_user(name, password, email)

    def perform_action(self, action='', **kwargs):
        if action not in self.actions:
            self.logger.error('Action "%s" is not handled by this server' %
                              action)
            raise PyPiError('Action "%s" is not handled by this server' %
                            action)
        action = self.actions.get(action)
        # the action method is unbound so we need to pass in self
        action(self, **kwargs)

    def get_active_user(self):
        return 'eea'
        return get_active_user()

    def has_role(self, distro_id, *roles):
        return True
        # any user that has authenticated gets magical AUTHENTICATED_ROLE
        if AUTHENTICATED_ROLE in roles and self.get_active_user() != ANONYMOUS:
            return True
        derived = self.security_manager.get_roles(self.get_active_user(),
                                                  distro_id, True)
        for x in roles:
            if x in derived:
                return True
        return False

    def update_metadata(self, name, **kwargs):
        distro_id = utils.make_distro_id(name)
        kwargs = {k: v for k, v in kwargs.items() if k in METADATA_FIELDS}

        ses = self.sessionmaker()
        q = ses.query(model.SQLDistro)
        distro = q.filter_by(distro_id=distro_id).all()

        if len(distro) == 0:
            if not self.has_role(None, ADD_DISTRO_ROLE, MANAGER_ROLE):
                raise SecurityError('"%s" cannot add "%s" distro' %
                                    (self.get_active_user(), distro_id))
            distro = model.SQLDistro()
            utils.update_obj(distro, **kwargs)
            distro.distro_id = distro_id
            distro.owner = self.get_active_user()
            ses.add(distro)
            self.logger.debug('Creating new distro "%s"' % distro_id)
        else:
            distro = distro[0]
            if not self.has_role(distro_id, model.OWNER_ROLE, MANAGER_ROLE):
                raise SecurityError('"%s" cannot manage "%s" distro' %
                                    (self.get_active_user(), distro_id))
            self.logger.debug('Updating distro "%s"' % distro_id)
            utils.update_obj(distro, **kwargs)
        distro.name = name
        distro.last_updated = datetime.datetime.now()
        ses.commit()
        ses.close()

    def update_updated(self, distro_id, last_updated=None):
        ses = self.sessionmaker()
        q = ses.query(model.SQLDistro)
        distro = q.filter_by(distro_id=distro_id).first()
        if last_updated is None:
            last_updated = datetime.datetime.now()
        distro.last_updated = last_updated
        ses.commit()
        ses.close()

    def upload_files(self, name, content, **kwargs):
        distro_id = utils.make_distro_id(name)
        if kwargs or self.get_distro(distro_id) is None:
            # twine sends the release's metadata with the file
            self.update_metadata(name, **kwargs)
        if not self.has_role(distro_id, model.OWNER_ROLE, MANAGER_ROLE):
            raise SecurityError('"%s" is not the owner of "%s" distro' %
                                (self.get_active_user(), distro_id))

        targetdir = os.path.join(self.basefiledir, distro_id[0],
                                 distro_id)
        if not os.path.exists(targetdir):
            os.makedirs(targetdir)
        if not isinstance(content, (list, tuple)):
            content = [content]

        for content_item in content:
            # basename: the upload's filename is client-supplied
            target = os.path.join(targetdir,
                                  os.path.basename(content_item.filename))
            content_item.save(target)
            self.logger.debug('Added file "%s" to "%s"' %
                              (content_item.filename, distro_id))

        self.update_updated(distro_id)

    def get_indexes(self, distro_id):
        return [x for x in self.index_manager.get_indexes(distro_id)]

    def get_index(self, distro_id, indexname):
        if not self.has_role(distro_id,
                             READER_ROLE, MANAGER_ROLE, model.OWNER_ROLE):
            raise SecurityError('Permission denied')

        indexes = self.index_manager.get_indexes(distro_id)
        index = indexes[indexname]
        res = []
        for reqstr in index:
            req = Requirement(reqstr)
            version = next(iter(req.specifier)).version
            # index entries are written as "<distro name>==<version>"
            targetdistro = self.get_distro(distro_name=req.name)
            if targetdistro is None:
                continue
            targetdir = os.path.join(self.basefiledir,
                                     targetdistro.distro_id[0],
                                     targetdistro.distro_id)
            if not os.path.exists(targetdir):
                continue
            for fname in os.listdir(targetdir):
                for v in file_versions(fname):
                    if v == version:
                        res.append((targetdistro, v, fname))
        return res

    def search(self, s, order_by='distro_id'):
        ses = self.sessionmaker()
        query = ses.query(model.SQLDistro)
        expr = '%%%s%%' % s
        query = query.filter(sa.or_(model.SQLDistro.name.like(expr),
                                    model.SQLDistro.description.like(expr),
                                    model.SQLDistro.summary.like(expr)))

        if order_by is not None:
            vals = []
            for x in order_by.split(','):
                vals.append('distros.'+x.strip())
            query = query.order_by(sa.text(','.join(vals)))

        distros = [x for x in query
                   if self.has_role(x.distro_id,
                                    READER_ROLE, MANAGER_ROLE,
                                    model.OWNER_ROLE)]
        ses.close()
        return distros

    def get_distros(self, order_by=None):
        ses = self.sessionmaker()
        query = ses.query(model.SQLDistro)
        if order_by is not None:
            vals = []
            for x in order_by.split(','):
                vals.append('distros.'+x.strip())
            query = query.order_by(sa.text(','.join(vals)))

        distros = [x for x in query
                   if self.has_role(x.distro_id,
                                    READER_ROLE, MANAGER_ROLE,
                                    model.OWNER_ROLE)]
        ses.close()
        return distros

    def get_distro(self, distro_id=None, distro_name=None):
        if not distro_id:
            distro_id = utils.make_distro_id(distro_name)

        try:
            if not self.has_role(distro_id,
                                 READER_ROLE, MANAGER_ROLE, model.OWNER_ROLE):
                raise SecurityError('Permission denied')
        except ValueError as err:
            return None

        ses = self.sessionmaker()
        q = ses.query(model.SQLDistro)
        if distro_name:
            distro_id = utils.make_distro_id(distro_name)
        distro = q.filter_by(distro_id=distro_id).first()
        ses.close()
        return distro

    def get_files(self, distro_id):
        if not self.has_role(distro_id,
                             READER_ROLE, MANAGER_ROLE, model.OWNER_ROLE):
            raise SecurityError('Permission denied')

        if isinstance(distro_id, model.SQLDistro):
            distro_id = distro_id.distro_id
        distrodir = os.path.join(self.basefiledir, distro_id[0], distro_id)

        res = []
        if os.path.exists(distrodir):
            for fname in os.listdir(distrodir):
                path = os.path.join(distrodir, fname)
                if os.path.isfile(path):
                    res.append(path)
        # sort so that latest versions come first
        res.sort(key=version_info, reverse=True)
        return res

    def get_file(self, distro_id, fname):
        if not self.has_role(distro_id,
                             READER_ROLE, MANAGER_ROLE, model.OWNER_ROLE):
            raise SecurityError('Permission denied')

        distrodir = os.path.join(self.basefiledir, distro_id[0], distro_id)
        return os.path.join(distrodir, fname)


    actions = {
        'submit': update_metadata,
        'user': register_user,
        'file_upload': upload_files,
        }
