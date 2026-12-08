# 测试与复核

## 自动化检查

- `pytest` 覆盖尺度转换、各向异性像素、已知面积和轴长、圆形方向、孔洞与相交颗粒、触边、损坏图像、项目迁移和覆盖保存、CSV 与叠加图。
- Qt 画布测试覆盖描边、顶点修改、撤消画线、标尺、缩放坐标、选择和 5690 × 10086 的分块读图。
- 安装测试执行静默安装、Windows 应用注册、开始菜单入口、实际安装应用启动、覆盖安装、卸载和用户研究文件保留。

## 回归照片

首次发布使用南京大学岩石教学薄片数据集的 300 张实拍 JPEG，含 120 个薄片编号、40 个教学岩石编号。文件夹中有转台角度和正交偏光变化。将同一薄片的照片和派生物放到同一个数据组。

执行脚本需要随工作交付的测试图集 ZIP，其中包含 `样例清单.csv` 与发布源 JPEG。照片档案可从 [南京大学数据集](https://doi.org/10.11922/sciencedb.j00001.00097) 查源，许可证为 CC BY 4.0。

```powershell
.\.venv\Scripts\python.exe -m scripts.validate_photos "路径\火成岩薄片验收图集-300张.zip" --report "照片回归.json"
```

测试先核对照片的 SHA-256 和解码尺寸，再在每张照片上放置已知几何的轮廓与分析区并检查输出。100 张走像素测量、100 张走等距物理尺度、100 张走非等距物理尺度。检验项目包括轮廓并集、孔洞、触边、待复核、区外、位置回查和导出。物理标定和轮廓来自已知测试参数。专家确认的矿物识别和实际标尺准确性需要独立评估。

原附件 PL29 的 5690 × 10086 拼接图另用于大图检查。杨宗锋等（2020）图 9 和表 2 可在对齐分析区、标尺和统计规则后进行区域级对照。 [论文](https://doi.org/10.13745/j.esf.sf.2020.5.34)

## PL29 二维对照（验证记录 v0.0.1）

用附件中的原尺寸 `image Panorama.jpg`。从论文图 9 左下插图恢复了分析区和轮廓，用原图颜色特征配准，不以表 2 数字拟合区域或阈值。原图上两处 1 mm 标尺的刻线中心距都是 267.5 px。两套测量引擎共用栅格掩膜及标尺。按四邻域判定触边，触边颗粒保留区内可见面积，单列于完整颗粒和粒径分布之外。

共同输入测得 670 个完整颗粒、2 个触边颗粒和 19.8778% 的面积占比，ROI 为 381.7927 mm²。两套引擎面积与质心一致至浮点精度。ImageJ 1.54g 对部分水平对称和相等方差的轮廓有数值差异。回归固定面积、质心、普通椭圆拟合、平移一致性、等方差和各向同性方位口径。论文表 2 可能对应的行记录 961 颗、380.02 mm² 与 12.7%。图版恢复的连并、细粒缺失和轮廓不确定性使这行只能作为范围对照。

本机复算需要附件的原图、论文 PDF、JDK 11 或更新版本，以及可信 ImageJ 1.x 的 `ij.jar`。直接读取 PDF 时另安装 `pypdf`。CI 使用有 SHA-256 的 ImageJ 1.54g 发行构件和程序生成的掩膜。

```powershell
python -m scripts.recover_pl29_figure "论文.pdf" "image Panorama.jpg" "PL29轮廓.json"
python -m scripts.validate_pl29 "image Panorama.jpg" "PL29轮廓.json" --java "路径\java.exe" --ij-jar "路径\ij.jar" --output "PL29结果" --raw-candidates
$env:PETROCONTOUR_IMAGEJ_JAVA = "路径\java.exe"
$env:PETROCONTOUR_IMAGEJ_JAR = "路径\ij.jar"
python -m pytest -q
```

### 原图轮廓复核

在同一原图上，将有可见基质分隔的粘连轮廓拆成独立对象。保留原轮廓中可见边界，只有原图明确显示基质的窄条才从面积中去除。小颗粒先在 ROI 内筛选与已有轮廓分开的紧凑光学域，再用原图放大复核。颜色、形态或边界有歧义的候选保留供人工判断。

```powershell
python -m scripts.review_pl29 apply "PL29轮廓.json" "大颗粒复核.json" "上半区小颗粒复核.json" "下半区小颗粒复核.json" --output "PL29复核轮廓.json"
python -m scripts.validate_pl29 "image Panorama.jpg" "PL29复核轮廓.json" --java "路径\java.exe" --ij-jar "路径\ij.jar" --output "PL29复核结果"
python -m scripts.review_pl29 compare "PL29结果\pl29-validation.json" "PL29复核结果\pl29-validation.json" --output "PL29复核差异.csv"
```

比较前核对原图、ROI 几何校验值、标尺、有效像素数和计数规则。逐项报告相对表 2 的绝对差缩小或增大了多少。新增回归覆盖细桥移除、保面积拆分、补录小颗粒、去重、触边和两套引擎的测量对照。公开 CI 使用合成案例。

私有数据包的“轮廓与复核”目录可用于复跑真实案例。将 `PETROCONTOUR_PL29_REVIEW` 指向该目录，然后运行 `python -m pytest -q tests/test_pl29_review.py`。它核查实拍案例 P0530 拆分后的三个掩膜、补查小颗粒 N0252 和 S0001，以及本轮固定区域的汇总结果。

按配准矩阵的面积比例将图版提取时的 4 像素限值换算成原图至少 577 px²。对此阈值的双软件复算随数据包留存。真实案例回归同时核查 759 个完整轮廓和按该限值保留的 696 个完整轮廓。
