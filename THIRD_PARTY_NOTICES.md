# Third-party components

The Windows installer includes the Python runtime, PySide6 Essentials and Shiboken, NumPy, Pillow, Matplotlib, and openpyxl. Their accompanying notices and license texts are installed in `licenses` and the applicable distribution metadata directories.

- Qt 6.8.3, PySide6 Essentials 6.8.3, and Shiboken 6.8.3 are distributed under LGPL-3.0. The Qt libraries remain separate DLLs in the installed application directory. The corresponding source packages are [Qt 6.8.3](https://download.qt.io/archive/qt/6.8/6.8.3/single/qt-everywhere-src-6.8.3.tar.xz) and [Qt for Python 6.8.3](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.8.3-src/pyside-setup-everywhere-src-6.8.3.tar.xz). Qt library modifications for your own use and debugging those modifications are permitted under the license.
- NumPy 2.2.6 is distributed under its BSD-style terms. Pillow 11.3.0 is distributed under HPND. The applicable distribution notices are included in the Windows package.
- Matplotlib 3.10.7 and its dependencies provide vector CSD charts. Openpyxl 3.1.5 and et-xmlfile provide XLSX import. xlrd 2.0.2 reads legacy XLS tables. The package includes the applicable notices from their distribution metadata.
- FontTools 4.69.1 provides the SVG path parser. Its MIT license and accompanying notices are included in the package.
- The native raster module uses pybind11 3.0.1 under the BSD-3-Clause license. Its notice is included in `licenses/pybind11.txt`.
- Python is distributed under the PSF license and the additional licenses included with the runtime.

## Practice photomicrographs

Lai Wen, Jiang Jingxin, Qiu Jiansheng, Yu Jinhai, and Hu Xiumian. *A photomicrograph dataset of rocks for petrology teaching at Nanjing University*. Science Data Bank, 2020. Original image bytes are distributed under the following filenames.

| Source photograph | Packaged filename |
| --- | --- |
| 火32橄榄玄武岩1-2.jpg | demo-thin-section.jpg |
| 火32橄榄玄武岩1-1.jpg | demo-ppl.jpg |
| 火32橄榄玄武岩1-5.jpg | demo-xpl45.jpg |

PetroContour supplies the four teaching outlines, calibration and approximate alignment. The comparison window transforms and crops the display only. The dataset authors did not provide these annotations.

[Dataset](https://doi.org/10.11922/sciencedb.j00001.00097) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)
