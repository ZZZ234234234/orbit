# -*- mode: python ; coding: utf-8 -*-
"""打包成单文件 exe。

onnxruntime 的 transformers 子包会把 torch / transformers / datasets 整条链拖进来，深度
推理用不到它们；不排掉的话包体是 2 GB，排掉之后只剩 pywin32 + Pillow + numpy + scipy +
onnxruntime。
"""
import os

from PyInstaller.utils.hooks import collect_dynamic_libs

EXCLUDES = [
    'torch', 'torchaudio', 'torchvision', 'triton', 'transformers', 'datasets',
    'diffusers', 'peft', 'safetensors', 'huggingface_hub', 'tokenizers',
    'sklearn', 'pandas', 'pyarrow', 'matplotlib', 'sympy', 'networkx',
    'IPython', 'jupyter', 'tensorflow', 'jax', 'flax', 'pytest', 'pydantic',
    'fastapi', 'httpx', 'requests', 'tqdm', 'fsspec', 'yaml', 'PIL.ImageQt',
]

binaries = collect_dynamic_libs('onnxruntime')

a = Analysis(
    ['run.pyw'],
    pathex=[],
    binaries=binaries,
    datas=[(os.path.join(SPECPATH, 'weights', 'depth_anything_v2_small_int8.onnx'), 'weights')],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Orbit',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
