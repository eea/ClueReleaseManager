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


def upload_strips_path():
    from clue.relmgr import pypi

    class Content(utils.AbstractContent):
        filename = '../../../evil.egg'

        def setup_stream(self):
            return io.BytesIO(b'x')

    tmp = tempfile.mkdtemp()
    try:
        files = os.path.join(tmp, 'files')
        p = pypi.PyPi(files, 'sqlite:///' + os.path.join(tmp, 'db'))
        p.update_metadata('foo')
        p.upload_files('foo', Content())
        assert os.listdir(os.path.join(files, 'f', 'foo')) == ['evil.egg']
        assert sorted(os.listdir(tmp)) == ['db', 'files']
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
    return suite


def main():
    runner = unittest.TextTestRunner()
    runner.run(test_suite())


if __name__ == '__main__':
    main()
