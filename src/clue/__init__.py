# namespace package (pkg_resources is gone from setuptools)
__path__ = __import__('pkgutil').extend_path(__path__, __name__)
