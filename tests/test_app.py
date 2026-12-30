"""The Windows tool, clicked through without a screen: scan, choose roles, preview, generate, batch.
Runs where PySide6 is installed (the Windows job on GitHub); skipped elsewhere."""
import os
import shutil
import time

import geopandas as gpd
import pytest
from shapely.geometry import box

from conftest import SAMPLES

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")


@pytest.fixture
def window(tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    qt = QApplication.instance() or QApplication([])
    from mapcomposer import app as desktop
    said = []
    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: said.append(a[-1]))
    # settings go to a throw-away file, never to the real ones of the person running the tests
    monkeypatch.setattr(desktop, "QSettings", lambda *a: QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat))
    shown = []
    monkeypatch.setattr(desktop.PreviewDialog, "exec", lambda self: shown.append(self))
    w = desktop.MainWindow()
    w.show()
    w.said, w.shown, w.qt = said, shown, qt

    def finish(seconds=120):
        end = time.time() + seconds
        while w.worker.isRunning() and time.time() < end:
            qt.processEvents()
            time.sleep(0.02)
        assert w.worker.wait(1000)
        for _ in range(20):
            qt.processEvents()
        assert not said, said
    w.finish = finish
    yield w
    w.close()


def test_scan_preview_generate(window, tmp_path):
    w = window
    data = tmp_path / "northeast_states"
    shutil.copytree(os.path.join(SAMPLES, "northeast_states"), data)
    w.folder_edit.setText(str(data))
    w.do_scan()
    assert w.vtable.rowCount() == 1 and w.vtable.cellWidget(0, 3).currentText() == "Admin"
    assert "Quality check" in w.logbox.toPlainText()
    assert w.tpl_combo.currentData() == "admin_map"
    w.title_edit.setText("Costs $5 and $6")
    w.preview(); w.finish()
    assert len(w.shown) == 1
    w.dpi_spin.setValue(100); w.paper_combo.setCurrentText("A4")
    w.generate(); w.finish()
    made = [f for f in os.listdir(data) if f.endswith((".pdf", ".png"))]
    assert len(made) == 2, w.logbox.toPlainText()


def test_web_mercator_plot_measures_true(window, tmp_path):
    w = window
    d = tmp_path / "plot"
    d.mkdir()
    gpd.GeoDataFrame({"name": ["A"]}, geometry=[box(608000, 2840000, 608100, 2840100)], crs=32646).to_crs(3857).to_file(d / "Boundary.shp")
    w.folder_edit.setText(str(d))
    w.do_scan()
    assert w.vtable.cellWidget(0, 3).currentText() == "Boundary"
    w.tpl_combo.setCurrentIndex(w.tpl_combo.findData("site_plan"))
    w.dpi_spin.setValue(100)
    w.generate(); w.finish()
    text = w.logbox.toPlainText()
    assert "UTM zone 46N" in text and "stretches lengths here by about 11%" in text
    area = float(text.split(" m² /")[0].split()[-1].replace(",", ""))
    assert abs(area - 10_000) < 10, text


def test_batch(window, tmp_path):
    w = window
    parent = tmp_path / "all"
    for n in ("northeast_states", "kohima_terrain"):
        shutil.copytree(os.path.join(SAMPLES, n), parent / n)
    w.tabs.setCurrentIndex(1)
    w.parent_edit.setText(str(parent))
    w.check_batch()
    assert [w.btable.item(i, 2).text() for i in range(2)] == ["ready", "ready"]
    w.dpi_spin.setValue(100)
    w.generate(); w.finish(200)
    assert "2 map(s) made, 0 skipped or failed" in w.logbox.toPlainText()


def test_layouts(window, tmp_path, monkeypatch):
    from mapcomposer import app as desktop
    w = window
    data = tmp_path / "northeast_states"
    shutil.copytree(os.path.join(SAMPLES, "northeast_states"), data)
    w.folder_edit.setText(str(data))
    w.do_scan()
    assert w.layout_combo.count() == 11 and w.layout_combo.currentData() == ""        # as before, until one is chosen
    monkeypatch.setattr(desktop.GalleryDialog, "exec", lambda self: setattr(self, "chosen", "atlas_plate") or 1)
    w.compare_layouts(); w.finish()
    assert w.layout_combo.currentText() == "Atlas plate" and w.theme_combo.currentData() == "atlas"
    w.dpi_spin.setValue(100); w.paper_combo.setCurrentText("A4")
    w.generate(); w.finish()
    assert len([f for f in os.listdir(data) if f.endswith((".pdf", ".png"))]) == 2, w.logbox.toPlainText()
