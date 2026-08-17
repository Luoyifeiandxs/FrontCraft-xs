# FrontCraft-xs client

Python + pywebview 本地桌面客户端骨架。

## Setup

```powershell
cd client
python -m pip install -e ".[dev]"
```

## Run

```powershell
python -m frontcraft
```

自动打开并关闭的空窗口冒烟测试：

```powershell
python -m frontcraft --smoke-test
```

## Test

```powershell
python -m pytest
```
