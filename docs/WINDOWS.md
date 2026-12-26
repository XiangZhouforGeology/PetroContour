# Windows 安装来源与代码签名

## 给使用者

请从 [PetroContour 正式发布页](https://github.com/XiangZhouforGeology/PetroContour/releases/latest) 下载 x64 安装程序，检查版本与该版本的签名说明。v0.3.0 的安装程序未签名，可能出现“Windows 已保护你的电脑”。安装包已包含图像计算模块及运行环境，无需另装 Python 或编译器。

安装和覆盖安装的最后一步会在后台启动一次 `PetroContour.exe --check-install`，检查实际窗口、图标、缩略图和选项是否可用。此步骤需要几秒钟，不打开研究数据，不增加开机自启，检查完即退出。直接复制程序目录会跳过此步骤。详见[启动和大图操作实测](VALIDATION.md)。

[微软对 SmartScreen 信誉的说明](https://learn.microsoft.com/zh-cn/windows/apps/package-and-deploy/smartscreen-reputation)指出，文件下载信誉与发布者信誉都会影响提示。即使带有有效签名，新文件也可能出现提醒。不要关闭系统防护。来源不明确、校验不一致或单位有安装限制时，请停止安装并联系管理员。

在 PowerShell 中切换到下载目录，执行以下命令。将输出的 SHA-256 与上面发布页中该版本的完整值逐字核对。校验值只能用来核对文件内容，无法代替发布者身份验证。

```powershell
$setup = ".\PetroContour-0.3.0-windows-x64-setup.exe"
Get-FileHash -LiteralPath $setup -Algorithm SHA256
Get-AuthenticodeSignature -LiteralPath $setup | Select-Object Status, SignerCertificate
```

## 给维护者

构建 v0.3.0 需要 Python 3.12 x64、Visual Studio Build Tools 的 C++ 桌面开发工作负载、Windows SDK 和 Inno Setup。安装 `requirements-dev.txt` 后，`scripts/build_windows.ps1` 会先编译 C++17 模块，再冻结程序。安装包自检会验证模块可用性。源码调试可按 [README](../README.md) 中的命令单独编译。

安装 Windows SDK 和 Inno Setup。使用拥有签名权限的 Windows 账户，将可信代码签名证书配置到该账户的个人证书库。私钥留在受控的签名设备或提供程序中。不要向仓库、聊天或发布页提交私钥、密码和证书包。

```powershell
Get-ChildItem -LiteralPath Cert:\CurrentUser\My -CodeSigningCert | Select-Object Subject, Thumbprint, NotAfter
$thumbprint = Read-Host "输入发布证书的 40 位指纹"
.\scripts\build_windows.ps1 -Python .\.venv\Scripts\python.exe -RequireSignature -SigningThumbprint $thumbprint
```

需要时可通过 `-SignTool` 和 `-TimestampUrl` 指定签名工具及 RFC 3161 时间戳服务。

- 构建脚本先检查证书的代码签名用途、有效期、信任链和私钥可用性。指定签名参数或要求签名时，失败会中断构建。
- [Windows SignTool](https://learn.microsoft.com/zh-cn/windows/win32/seccrypto/signtool) 根据指纹选择证书，文件摘要与时间戳摘要均用 SHA-256。[Inno Setup 的签名流程](https://jrsoftware.org/ishelp/topic_setup_signtool.htm)处理安装和卸载程序。构建完成后核对签名，再生成安装包校验值。
- 在没有安装过 PetroContour 的独立 Windows 账户上运行 `scripts/test_windows_installer.ps1`。对于已签名的安装包，测试还会核对已安装程序和卸载器的签名、时间戳及发布者指纹。

不传签名参数时，脚本会明确提示本次构建未签名。公开 CI 使用这一模式，不接触发布者私钥。
