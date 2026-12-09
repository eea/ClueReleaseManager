from setuptools import find_packages, setup

base_version = '1.0.0'

readme = open('README.txt').read().strip()
history = open('HISTORY.txt').read().strip()

url = 'http://projects.serverzen.com/pm/p/cluemapper/ClueReleaseManager'

setup(name='ClueReleaseManager',
      version=base_version,
      description="An implementation of a PyPi server",
      long_description=readme + "\n" + history,
      classifiers=[
          "Programming Language :: Python :: 3",
          "Topic :: Software Development :: Libraries :: Python Modules",
          ],
      keywords='',
      author='Rocky Burt',
      author_email='rocky@serverzen.com',
      url=url,
      license='BSD',
      package_dir={'': 'src'},
      packages=find_packages('src'),
      package_data={'clue.relmgr.templates': ['*.html'],
                    'clue.relmgr.static': ['*.css', '*.ico']},
      zip_safe=False,
      python_requires=">=3.13",
      install_requires=[
          'SQLAlchemy == 2.1.10',
          'Werkzeug == 3.1.9',
          'Jinja2 == 3.1.6',
          'docutils == 0.15.2',  # newer versions change the description HTML
          'packaging == 26.4',
          ],
      entry_points={
          'console_scripts': [
              'cluerelmgr-server = clue.relmgr.main:main',
              'cluerelmgr-admin = clue.relmgr.cmdtool:main',
              ],
          },
      )
