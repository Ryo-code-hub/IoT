"""Local integration check. Run with a dedicated local broker, no other publishers."""
import argparse
import csv
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtTest import QTest
from .app import QApplication, Window


def check(port):
    app = QApplication.instance() or QApplication([])
    window = Window()
    window.port.setValue(port)
    window.show()

    def wait_for(condition):
        deadline = time.monotonic() + 12
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(25)
        assert condition(), (window.mode, window.total)

    def publish():
        process = subprocess.Popen([sys.executable, '-m', 'publisher.cli', '--port', str(port),
                                    '--station', 'all', '--bundle', '--limit', '3',
                                    '--qos', '1', '--interval-ms', '50', '--missing-policy', 'send_null'],
                                   stdout=subprocess.DEVNULL)
        try:
            wait_for(lambda: process.poll() is not None)
            assert process.returncode == 0
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    try:
        window.connect_btn.click()
        wait_for(lambda: window.mode == 'subscribed')
        publish()
        wait_for(lambda: window.total >= 36)
        window.flush()
        assert window.total == 36 and window.dashboard.invalid_frames == 0
        assert len(window.dashboard.stations) == 3
        window.map.buttons['station_02'].click()
        assert window.dashboard.selected == 'station_02' and '图书馆' in window.location.text()
        assert all(label.text() != '--' for label in window.values.values())
        window.limits['temperature'].setValue(-50)
        assert '温度' in window.alarm.text()
        window.topic.setCurrentText('iot/env/+/temperature')
        window.apply_btn.click()
        wait_for(lambda: 'iot/env/+/temperature' in window.current.text())
        publish()
        wait_for(lambda: window.total >= 45)
        window.cancel_btn.click()
        wait_for(lambda: window.mode == 'unsubscribed')
        publish()
        QTest.qWait(350)
        assert window.total == 45
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'log.csv'
            window.save_log(path)
            with path.open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.reader(stream))
            assert len(rows) == 46 and all(r[3].endswith('/temperature') for r in rows[-9:])
        window.apply_btn.click()
        wait_for(lambda: window.mode == 'subscribed')
        window.connect_btn.click()
        wait_for(lambda: window.mode == 'offline')
        assert window.total == 45
        print('PASS: 3 stations, 36 frames + 9 filtered + 0 after unsubscribe, alerts, map, CSV, resubscribe')
    finally:
        window.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=1883)
    check(parser.parse_args().port)
