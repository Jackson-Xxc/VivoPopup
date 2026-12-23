# VivoPopup

<img src="assets/app-icon/vivopopup.png" width="88" alt="耳机与模式滑杆图标">

VivoPopup 是适用于 Windows 的 vivo 耳机桌面面板。把耳机与电脑配对后，可以在桌面查看左耳、右耳和充电盒的电量。打开盒盖或取出耳机时，面板会播放对应动画。连接 TWS 5 后，可以直接在面板上切换降噪、通透和关闭模式。

![vivo TWS 5 实机弹窗，显示双耳佩戴状态、A2DP 和 AAC、蓝牙信号、三项电量及通透模式](docs/screenshots/tws5-panel-1.4.16.png)

## 看懂面板

- **电量环**从左到右对应左耳、右耳和充电盒。橙色提示电量低至 20% 或以下，灰色的「上次」表示历史读数。
- **蓝牙信号**来自耳机的低功耗蓝牙广播。数值越接近 0，信号越强。30 秒没有新读数时显示「上次」，两分钟后显示横线。这个读数无法直接反映音乐传输中的丢包。
- **音频协议**显示在设备名称下方。A2DP 用于立体声播放，HFP 用于免提通话。Windows 提供本次连接的编码信息后，面板会显示 AAC、SBC 等编码名称。
- **开盖与取放**可以通过蓝牙广播更新。连接 TWS 5 后，面板还会根据耳机回报显示佩戴状态，并高亮当前降噪模式。

## 安装与使用

1. 在支持蓝牙的 Windows 10 2004 或更高版本、Windows 11 x64 电脑上，从 [Releases](https://github.com/Jackson-Xxc/VivoPopup/releases/latest) 下载 Windows 安装包。
2. 先在 Windows 蓝牙设置中配对耳机，再启动 VivoPopup。程序按 Windows 记录的设备名称识别型号。
3. 拖动面板可以调整桌面位置。右上角菜单可以切换登录自启动或退出程序。

## 弹窗配色

弹窗动画按型号使用固定配色。vivo TWS 4 始终显示深海蓝，vivo TWS 5 始终显示黑色。即使连接同型号的其他配色，动画也沿用该型号的固定颜色。其他配色的设备兼容性尚未实机验证。

## 从源码运行

在 Windows x64 安装包含 Tcl/Tk 的 Python 3.14。编译音频监测模块需要 Visual Studio Build Tools 的 C++ x64 工具和 Windows SDK。以下命令在项目根目录的 PowerShell 中运行。

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\packaging\build_audio.ps1
.\.venv\Scripts\python.exe popup.py
```

## 构建安装包

安装 Inno Setup 6，并将 ISCC.exe 所在目录加入 PATH，或通过环境变量 VIVOPOPUP_ISCC 指定编译器路径。构建脚本会导出多尺寸 ICO，运行单元测试，再编译应用和安装包。

```powershell
.\.venv\Scripts\python.exe -m pip install PyInstaller==6.22.3
.\packaging\build.ps1
```

安装包输出至 release 目录。安装版的状态及诊断记录保存在当前用户的本地应用数据目录。

## 素材

耳机展示动画基于 vivo 产品展示素材制作。VivoPopup 是独立桌面工具，vivo 品牌和产品素材归原权利人所有。
