"""星枢工具箱 (XingShu Toolbox / chudong_toolbox).

A lightweight, multi-function game-optimization toolbox built with PySide6.
A lightweight, modular Windows system & gaming optimization toolbox built with PySide6.
performance, footprint and completing the previously missing/weak modules.

Architecture overview
---------------------
* ``core``     - application shell, theme, admin/UAC, registry, workers, logging
* ``modules``  - feature panels: gpu, dlss, power, cleanup, network,
  services, tweaks, settings
* ``tray``     - system-tray integration

Each feature panel is a ``QWidget`` subclass described by a page manifest.
Adding a new tool requires exactly two edits (v1.2.52 / F1 起；旧的"三处手工对齐"
已废除，不要再往 ``core/app.py`` 里加导航/页面/搜索字面量):
    1. write a ``Panel(QWidget)`` class in ``modules/<id>/panel.py``
    2. add ``modules/<id>/manifest.py`` declaring ``PAGE = PageDescriptor(...)``
       and put ``<id>`` into ``core/framework/registry.py::NAV_LAYOUT``
   页面导入仍是懒加载：manifest 只放声明数据，禁止 import panel 或 PySide6。
   ``build.spec`` 由 NAV_LAYOUT 派生 hiddenimports，新增页面无需再手抄打包清单。
"""

__version__ = "2.2.0"
__app_name__ = "星枢工具箱"
