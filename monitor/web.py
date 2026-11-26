import os
import json
import time
import threading
from pathlib import Path
from datetime import datetime

from flask import Flask, render_template, jsonify, request
from flask_socketio import SocketIO

app = Flask(__name__, template_folder=str(Path(__file__).parent / "templates"),
            static_folder=str(Path(__file__).parent / "static"))
socketio = SocketIO(app, cors_allowed_origins="*", async_mode='threading')

_scheduler = None


@app.route('/')
def dashboard():
    return render_template('dashboard.html')


@app.route('/api/duts')
def api_duts():
    return jsonify(_scheduler.get_dut_list())


@app.route('/api/status')
def api_status():
    return jsonify(_scheduler.get_all_status())


@app.route('/api/submit', methods=['POST'])
def api_submit():
    data = request.json
    dut_ids = data.get('duts', [])
    mode = data.get('mode', 'fct')
    suite = data.get('suite', None)
    results = []
    for dut_id in dut_ids:
        try:
            _scheduler.submit(dut_id, mode, suite)
            results.append({'dut_id': dut_id, 'ok': True})
        except Exception as e:
            results.append({'dut_id': dut_id, 'ok': False, 'error': str(e)})
    return jsonify({'results': results})


@app.route('/api/stop/<dut_id>', methods=['POST'])
def api_stop(dut_id):
    _scheduler.stop(dut_id)
    return jsonify({'ok': True})


@app.route('/api/stop_all', methods=['POST'])
def api_stop_all():
    _scheduler.stop_all()
    return jsonify({'ok': True})


def _status_pusher():
    """后台线程: 每2秒通过 WebSocket 推送状态"""
    while True:
        try:
            if _scheduler:
                status = _scheduler.get_all_status()
                socketio.emit('status_update', status)
        except Exception:
            pass
        time.sleep(2)


def start_monitor(scheduler, port=8080):
    """启动 Web 监控面板"""
    global _scheduler
    _scheduler = scheduler
    t = threading.Thread(target=_status_pusher, daemon=True)
    t.start()
    socketio.run(app, host='0.0.0.0', port=port, allow_unsafe_werkzeug=True)
