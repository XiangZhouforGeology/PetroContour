"""Build the optional CPU accelerator in place using the active CPython toolchain."""

from pathlib import Path
import os
import sys

from pybind11.setup_helpers import Pybind11Extension, build_ext
from setuptools import setup


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parents[1])
    if sys.platform == "win32":
        flags = ["/O2", "/utf-8", "/EHsc"]
    else:
        flags = ["-O3"]
    extension = Pybind11Extension("petrocontour._raster", ["native/raster.cpp"],
                                  cxx_std=17, extra_compile_args=flags)
    setup(name="petrocontour-raster", packages=["petrocontour"], ext_modules=[extension],
          cmdclass={"build_ext": build_ext},
          script_args=["build_ext", "--inplace", "--force", *sys.argv[1:]])
