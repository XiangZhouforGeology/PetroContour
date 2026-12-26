# PetroContour

PetroContour 是面向岩石学和地质研究者的 Windows 二维颗粒测量工作台。软件可将岩相照片、颗粒掩膜或已有测量换算到同一物理尺度，导出晶体粒度分布（CSD）分箱表和矢量曲线。

[下载 Windows x64 安装包](https://github.com/XiangZhouforGeology/PetroContour/releases/latest) · [安装与签名说明](docs/WINDOWS.md) · [操作指南](docs/WORKFLOW.md) · [测试与复核](docs/VALIDATION.md)

![工作台中的图像工程、测量表作图与操作示例](docs/images/workbench-v030.png)

**已有其他软件测出的粒度数据？** 在工作台点 **测量表作图**。可直接粘贴 Excel 单元格，或勾选多个文件和工作表合并计算。单列粒径即可画直方图和累计曲线，有完整长短轴、标尺和有效分析面积时还可计算三维 CSD。无需原图。点击 **试算两张示例表** 即可体验。[操作指南](docs/TABLES.md) · [下载 Excel 示例](petrocontour/assets/measurement-demo.xlsx)

第一次使用可在工作台打开[橄榄玄武岩练习工程](docs/PRACTICE.md)。选中颗粒，点右侧 **偏光对照**，隐藏或显示轮廓，比较同一截面在三张照片中的外缘与内部裂隙。练习只圈出 4 个截面，统计仅供演示。

点各步骤旁的 **看示例** 或按 **F1**，对照标定、取样、细分和重算前后的图解。日常工作可直接拖入原图，软件在旁边建立同名 `.pcproj`。再次打开该原图，会继续上次保存的工程。

大图可[分区复核](docs/PARTICLE-REVIEW.md)。分割后按 **B** 拖框，点 **确认并继续** 逐颗检查。点 **全图** 看各区进度，或点 **下一块** 跳到还有待复核颗粒的区域。**Ctrl+S** 保存各区位置和修订记录。分区不改变有效分析面积或 CSD 范围。

**v0.3.0** 取消默认的 20,000 个轮廓与 600,000 段水平前景限制。自动分割始终使用 20 px² 最小面积，手动模式沿用指定值。大型工程受可用内存和轮廓复杂度影响。升级后原工程保留上次保存的分割。如需按新规则重新分割，建议先另存工程，防止替换已有复核。详见[架构与计算一致性](docs/ARCHITECTURE.md)。

![练习工程中的分割叠加、单颗详情和复核队列](docs/images/review-v030.png)

两张界面截图中的原始薄片图来自赖文等的[南京大学岩石教学薄片显微图像数据集](https://doi.org/10.11922/sciencedb.j00001.00097)，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 使用。工作台包含裁切与渐变遮罩，练习轮廓由 PetroContour 标绘。[来源与说明](docs/PRACTICE.md)

在 **复核队列** 与 **统计概况** 之间切换，可核对逐颗测量和整个工程的分布。**Ctrl+K** 输入颗粒编号或搜索操作，**F4 / F8** 收放左右面板，**F11** 进入或退出专注复核。大图分割期间可以浏览原图、切换视野或取消任务。

导图前可预选矿物和观测方式。点 **多选** 同时选择多种矿物或元素，点列表行末 **ⓘ** 查看[镜下特征与多矿物取样说明](docs/MINERALS.md)。新建工程会带入预选值，已有工程沿用保存的记录。

顶部 **主题** 可切换岩白蓝、深空蓝、砂岩棕与暮光紫。图像上方可直接切换 **原图 / 叠加复核 / 分割图**，对照同一位置。图层、文件名、平移和缩放集中在同一行。从右下角测量表选颗粒，视野会自动居中缩放，多选可一起查看。

**中国地质大学（武汉） 周翔** · [zhouxiang@cug.edu.cn](mailto:zhouxiang@cug.edu.cn)

## 从原图到复核后的 CSD

导入原图，标定标尺，圈定分析区后点 **一键分割并计算**。可直接查看试算，或点击分割图上的颗粒，按右侧详情重新圈定、细分、合并及分类。点 **重算并查看结果** 使用当前轮廓，无需重新分割。结果页支持勾选一类或多类，对照分割预览、测量表、CSD、三轴比和面积与体积占比。双击逐粒表即可回到原图修订。

**查看结果 → 分组设置三维晶形** 可按灰度类别、矿物、原图平均灰度区间或手选颗粒指定不同的短、中、长轴比。可逐组查看 CSD 及合计曲线。详见[分组计算方法](docs/CSD.md)。

**保存结果 → 定位 SVG** 可直接找到 `CorelDRAW-可编辑轮廓.svg`。每颗一条独立路径，带编号版本另存。原图旁的 `原文件名-PetroContour` 还包含工程快照、透明 PNG 和统计表。已有测量表可点左下方 **测量表作图**，掩膜或 .csd 可点 **独立文件分析**。详见[工程工作流与结果说明](docs/WORKFLOW.md)。

| 输入 | 支持的文件及主要条件 |
| --- | --- |
| 岩相照片 | JPG、PNG、TIFF、BMP，支持单张原图或已有拼接图 |
| 外部矢量 | 复核时导入 SVG，或粘贴 SVG、两列 X / Y 像素坐标。定位预览后追加轮廓 |
| 颗粒掩膜 | 二值图或整数标签图，带标尺及 ROI 掩膜、全图区域或实际分析面积 |
| 逐粒测量 | ImageJ CSV、TSV、TXT、XLSX，或 PetroContour 测量 ZIP |
| 已有项目 | PetroContour `.pcproj` 或包含逐粒数据的 CSDCorrections `.csd` |

输出有 `csd_table.csv`、`csd_curve.svg`、`csd_metadata.json` 和标准化的逐粒测量表。原图输入另导出分割预览。原图分割受阈值和矿物光学表现影响。立体校正采用随机取向椭球模型，模型假设和拟合诊断随结果导出。 [自动 CSD 使用与结果口径](docs/CSD.md)

## 灰度取样识别

打开照片，划定岩样有效区。选择矿物后点 **按矿物取样分割**，逐一给样点指定矿物。多个样点可代表同一类。未指定目标时用 **点取多组灰度**。处在多个灰度范围内的像素归入最近的样点。灰度 TIFF 保留原始灰度数值，RGB 图像按亮度取灰度。自动明暗分割只找候选，不会根据名称自动鉴定矿物。

点击 **生成可复核颗粒**，按类别将轮廓带回工作台。也可单独导出二值 PNG，或导入已配准的类别和元素掩膜。相近灰度可能来自不同矿物，相互接触的同灰度区域也可能连成一块。

## 颗粒复核

按住 **Shift** 在叠加复核或分割图上点选多颗，支持批量设置类别、确认、删除和合并。分离片段可保留间隙并按一颗测量。单选颗粒后右击边线增加顶点，右击顶点删除。低反差连片区域可按 1∶3 等矩形规则试分，应用后仍需核查晶界。参见[颗粒复核操作说明](docs/PARTICLE-REVIEW.md)。

## 安装与使用

1. 从 [GitHub Releases](https://github.com/XiangZhouforGeology/PetroContour/releases) 下载 Windows x64 安装程序，核对发布说明和 SHA-256。若 Windows 提示无法识别的应用，请先看 [安装来源与签名说明](docs/WINDOWS.md)。
2. 导入 JPG、PNG、TIFF 或 BMP，或使用程序内置的正交偏光橄榄玄武岩照片体验流程。
3. 在 **原图与标尺** 下选常见矿物或输入自定义研究目标。可搜索“辉石”等名称片段。用标尺两端标定或输入仪器给出的每像素实际长度。缺少尺度时使用像素单位。
4. 圈定有效区域。按 Enter 或双击闭合。选中已有颗粒后可拖动顶点修订。新分割默认含待复核轮廓，旧工程首次打开保留仅已确认规则。
5. 保存 `.pcproj` 以继续编辑，或导出 ZIP，内含逐颗 CSV、区域汇总 CSV、全分辨率叠加 PNG 和保存轮廓、校准及原图校验值的 JSON。

在 Windows 的**设置 → 应用 → 已安装的应用**卸载 PetroContour。软件按当前用户安装。用户保存到研究目录的原图、项目和导出结果保留在原目录中。

## 测量口径

- 颗粒以填充轮廓的二阶中心矩和等面积约束测量椭圆长轴、短轴及长轴方位。角度从显示图像的 x 轴起顺时针量取，按 180° 周期报告。
- 完整颗粒参与粒径与方向统计。触边颗粒单独计数，落在有效区域内的可见部分参与面积占比。面积占比使用选定计算范围的并集面积，重叠像素只计一次。
- CSV 区分待复核、区外、触边和退化轮廓。示例照片的轮廓用于演示工作流。阈值候选依赖图像对比度和人工确认。
- 大图以缩略预览和分块显示，测量与导出仍使用原始分辨率。保存后的坐标对应应用 EXIF 方向的原图像素，通过项目中的来源尺寸和方向可追溯。

## 开发与复现

Windows 10/11 x64，Python 3.12，PowerShell。编译加速模块需安装 Visual Studio Build Tools，选择 C++ 桌面开发、MSVC x64 工具链与 Windows SDK。源码可跳过编译步骤运行 Python 参考实现，正式安装包包含编译好的模块。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe scripts\build_native.py
.\.venv\Scripts\python.exe run_petrocontour.py --demo
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe run_petrocontour.py --smoke
```

使用 [Inno Setup](https://jrsoftware.org/isdl.php) 编译安装包。在本机脚本找不到 ISCC 时，可用 `-Iscc` 传入编译器路径。

```powershell
.\scripts\build_windows.ps1 -Python .\.venv\Scripts\python.exe
$version = .\.venv\Scripts\python.exe -c "from petrocontour import __version__; print(__version__)"
.\scripts\test_windows_installer.ps1 -Installer ".\dist\PetroContour-$version-windows-x64-setup.exe"
```

仓库从主分支提交运行 Windows 单元测试。从版本标签构建安装程序，并验证安装、启动、升级和卸载。研究数据与程序版本共同记录在复核报告中。

应用、安装包与新验证报告的版本统一取自 `petrocontour/__init__.py`。每次提交前将补丁版本加 1。

- [测试与复核口径](docs/VALIDATION.md)
- [版本与工作计划](docs/ROADMAP.md)
- [变更记录](CHANGELOG.md)
- [第三方组件与演示数据来源](THIRD_PARTY_NOTICES.md)
