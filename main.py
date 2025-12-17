import sys
import os
import re
import json
import requests
import jwt
from PyQt6.QtWidgets import (QApplication, QMainWindow, QFileDialog, QMenu, QWidget, 
                             QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QInputDialog, QMessageBox, QDialog, QPushButton)
from PyQt6.QtCore import Qt, QPoint, QThread, pyqtSignal, QObject, QMutex
from PyQt6.QtGui import QAction, QFont, QColor, QPalette, QCursor, QPainter, QPen, QTextCursor
from PyQt6.QtMultimedia import QAudioSink, QAudioFormat, QMediaDevices, QAudio
import ebooklib
from ebooklib import epub
from bs4 import BeautifulSoup

# --- Log Dialog ---
class LogDialog(QDialog):
    def __init__(self, logs, parent=None):
        super().__init__(parent)
        self.setWindowTitle("日志 (Logs)")
        self.resize(500, 200) 
        
        layout = QVBoxLayout(self)
        self.text_edit = QTextEdit(self)
        self.text_edit.setReadOnly(True)
        self.text_edit.setPlainText(logs)
        layout.addWidget(self.text_edit)

    def showEvent(self, event):
        if self.parentWidget():
            parent_geo = self.parentWidget().geometry()
            dialog_geo = self.geometry()
            x = parent_geo.center().x() - dialog_geo.width() // 2
            y = parent_geo.center().y() - dialog_geo.height() // 2
            self.move(x, y)
        super().showEvent(event)

class StyledDialog(QDialog):
    def __init__(self, title, text, buttons, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        
        layout = QVBoxLayout(self)
        
        label = QLabel(text, self)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("padding: 20px; font-size: 14px;")
        layout.addWidget(label)
        
        btn_layout = QHBoxLayout()
        self.clicked_btn_text = None
        
        for btn_text in buttons:
            btn = QPushButton(btn_text, self)
            btn.clicked.connect(lambda checked, t=btn_text: self.on_btn_click(t))
            btn_layout.addWidget(btn)
            
        layout.addLayout(btn_layout)
        
    def showEvent(self, event):
        if self.parentWidget():
            parent_geo = self.parentWidget().geometry()
            dialog_geo = self.geometry()
            x = parent_geo.center().x() - dialog_geo.width() // 2
            y = parent_geo.center().y() - dialog_geo.height() // 2
            self.move(x, y)
        super().showEvent(event)
        
    def on_btn_click(self, text):
        self.clicked_btn_text = text
        self.accept()

class TTSManager(QObject):
    log_signal = pyqtSignal(str)
    playback_finished_signal = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.api_key = None
        self.group_id = None
        self.voice_id = None
        self.sentences = []
        self.current_index = 0
        self.is_playing = False
        self.is_paused = False 
        self.is_playing_sentence = False 
        self.worker = None
        self.audio_cache = {} # Cache for audio bytes
        
        # Audio Device
        self.audio_format = QAudioFormat()
        self.audio_format.setSampleRate(44100)
        self.audio_format.setChannelCount(1)
        self.audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self.audio_sink = QAudioSink(QMediaDevices.defaultAudioOutput(), self.audio_format)
        self.audio_sink.setBufferSize(10 * 1024 * 1024) 
        self.audio_device = None
        self.audio_sink.stateChanged.connect(self.on_audio_state_changed)

    def start_synthesis(self, text, api_key, group_id, voice_id):
        self.stop(emit_signal=False) 
        
        self.api_key = api_key
        self.group_id = group_id
        self.voice_id = voice_id
        self.audio_cache = {} # Clear cache on new start
        
        self.sentences = self.split_text(text)
        if not self.sentences:
            self.log_signal.emit("没有可合成的文本")
            self.playback_finished_signal.emit()
            return

        self.log_signal.emit(f"开始合成，共 {len(self.sentences)} 句 (串行模式)")
        
        self.current_index = 0
        self.is_playing = True
        self.is_paused = False
        self.is_playing_sentence = False
        
        # Start Audio Device
        if self.audio_sink.state() == QAudio.State.ActiveState:
            self.audio_sink.stop()
        self.audio_sink.reset()
        
        self.audio_device = self.audio_sink.start()
        if not self.audio_device:
             self.log_signal.emit("无法启动音频设备")
             self.is_playing = False
             self.playback_finished_signal.emit() 
             return
        
        # Start first request
        self.request_sentence(self.current_index)

    def pause(self):
        if not self.is_playing: return
        self.is_playing = False
        self.is_paused = True
        self.log_signal.emit("暂停播放")
        
        # Stop audio
        self.audio_sink.stop()
        
        # Stop worker
        if self.worker:
            if self.worker.isRunning():
                self.worker.terminate()
                self.worker.wait()
            self.worker.deleteLater()
            self.worker = None

    def resume(self):
        if not self.is_paused: return
        self.is_playing = True
        self.is_paused = False
        self.log_signal.emit(f"恢复播放 (从第 {self.current_index + 1} 句开始)")
        
        # Restart audio device
        self.audio_sink.reset()
        self.audio_device = self.audio_sink.start()
        
        # Re-request current sentence
        self.request_sentence(self.current_index)

    def split_text(self, text):
        parts = re.split(r'([。！？.!?\n]+)', text)
        sentences = []
        current = ""
        for part in parts:
            current += part
            if re.search(r'[。！？.!?\n]+', part):
                if current.strip():
                    sentences.append(current.strip())
                current = ""
        if current.strip():
            sentences.append(current.strip())
        return sentences

    def request_sentence(self, index):
        if not self.is_playing or index >= len(self.sentences):
            return

        # Check cache first
        if index in self.audio_cache:
            self.log_signal.emit(f"命中缓存: 第 {index+1} 句")
            self.on_request_finished(index, self.audio_cache[index], "CACHE")
            return

        text = self.sentences[index]
        self.log_signal.emit(f"正在请求第 {index+1} 句...")
        
        self.worker = TTSRequestWorker(index, text, self.api_key, self.group_id, self.voice_id, "speech-2.6-hd")
        self.worker.finished_signal.connect(self.on_request_finished)
        self.worker.error_signal.connect(self.on_request_error)
        self.worker.start()

    def on_request_finished(self, index, audio_bytes, trace_id):
        if not self.is_playing: return
        
        if trace_id != "CACHE":
            self.log_signal.emit(f"第 {index+1} 句合成完成 (Trace: {trace_id})，开始播放")
            # Store in cache
            self.audio_cache[index] = audio_bytes
            # Cleanup old cache (keep last 3)
            keys_to_remove = [k for k in self.audio_cache if k < index - 3]
            for k in keys_to_remove:
                del self.audio_cache[k]
        
        # Cleanup worker
        if self.worker:
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
        
        # Play audio
        if audio_bytes:
            self.is_playing_sentence = True 
            written = self.audio_device.write(audio_bytes)
            if written < len(audio_bytes):
                self.log_signal.emit(f"警告: 音频缓冲区溢出 ({written}/{len(audio_bytes)} bytes written)")
        else:
            # Skip if empty
            self.current_index += 1
            self.request_sentence(self.current_index)

    def on_request_error(self, index, error_msg):
        self.log_signal.emit(f"第 {index+1} 句错误: {error_msg}")
        
        if self.worker:
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
            
        # Skip to next
        self.current_index += 1
        self.request_sentence(self.current_index)

    def on_audio_state_changed(self, state):
        # When audio sink becomes Idle, it means the current chunk finished playing
        if state == QAudio.State.IdleState and self.is_playing:
            if self.is_playing_sentence:
                # Only advance if we were actually playing something
                self.is_playing_sentence = False
                self.current_index += 1
                
                if self.current_index >= len(self.sentences):
                     self.log_signal.emit("播放结束")
                     self.stop()
                     self.playback_finished_signal.emit()
                else:
                    self.request_sentence(self.current_index)

    def stop(self, emit_signal=True):
        self.is_playing = False
        self.is_paused = False
        self.is_playing_sentence = False
        self.audio_sink.stop()
        self.audio_sink.reset()
        
        if self.worker:
            if self.worker.isRunning():
                self.worker.terminate()
                self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
            
        if emit_signal:
            self.playback_finished_signal.emit()

class StealthTextEdit(QTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameStyle(0)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Removed padding for debugging, added red border
        self.setStyleSheet("background: transparent; border: none; padding: 0px;")
        self.document().setDocumentMargin(0) # Remove internal document margin
        self.parent_window = parent
        self.drag_start_pos = None
        self.window_start_pos = None
        self.is_dragging_window = False

    def contextMenuEvent(self, event):
        if self.parent_window:
            self.parent_window.contextMenuEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start_pos = event.globalPosition().toPoint()
            if self.parent_window:
                self.window_start_pos = self.parent_window.pos()
            
            cursor = self.cursorForPosition(event.pos())
            block = cursor.block()
            if cursor.atEnd() and not self.document().isEmpty():
                 self.is_dragging_window = True
            
            if event.pos().y() < 30 or event.pos().x() < 10 or event.pos().x() > self.width() - 10:
                self.is_dragging_window = True
            else:
                self.is_dragging_window = False
                
            # Allow setting cursor
            self.setTextCursor(cursor)
                
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.is_dragging_window and (event.buttons() & Qt.MouseButton.LeftButton):
            if self.drag_start_pos and self.window_start_pos:
                delta = event.globalPosition().toPoint() - self.drag_start_pos
                if self.parent_window:
                    self.parent_window.move(self.window_start_pos + delta)
                return 
        
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.is_dragging_window = False
        super().mouseReleaseEvent(event)

class StealthReader(QMainWindow):
    def __init__(self):
        super().__init__()
        
        self.setWindowTitle("Stealth Reader")
        self.setGeometry(100, 100, 600, 150) # Reduced height by approx 2/3
        
        # --- Stealth & Transparency Setup ---
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        
        # --- UI Components ---
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        self.layout = QVBoxLayout(self.central_widget)
        self.layout.setContentsMargins(0, 0, 0, 0)
        
        # Use Custom Text Edit
        self.text_edit = StealthTextEdit(self)
        self.text_edit.setPlaceholderText("右键点击打开文件...")
        
        self.layout.addWidget(self.text_edit)
        
        # --- Playback Control Icon ---
        # Parent to central_widget to ensure it can be raised above text_edit
        self.speaker_label = QLabel("⏸️", self.central_widget) 
        self.speaker_label.setStyleSheet("color: gray; font-size: 20px;")
        self.speaker_label.move(self.width() - 50, self.height() - 30)
        self.speaker_label.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.speaker_label.mousePressEvent = self.toggle_playback
        self.speaker_label.hide() # Hidden by default
        
        # --- State ---
        self.content = ""
        self.old_pos = None
        self.resizing = False
        self.resize_margin = 20
        self.api_key = None
        self.voice_id = None
        self.logs = []
        self.waiting_for_start_pos = False
        
        # TTS Manager
        self.tts_manager = TTSManager()
        self.tts_manager.log_signal.connect(self.log_message)
        self.tts_manager.playback_finished_signal.connect(self.on_playback_finished)
        
        # Initial Font
        self.current_font_size = 18
        self.current_font_family = "Helvetica Neue"
        self.current_font_weight = QFont.Weight.Thin
        self.text_color = QColor("black")
        self.update_font()
        
        # Debug Timer
        QTimer.singleShot(2000, self.debug_geometry)

    def debug_geometry(self):
        print(f"DEBUG: Window: {self.width()}x{self.height()}")
        print(f"DEBUG: Central: {self.central_widget.geometry()}")
        print(f"DEBUG: TextEdit: {self.text_edit.geometry()}")
        print(f"DEBUG: Viewport: {self.text_edit.viewport().geometry()}")

    def resizeEvent(self, event):
        # Position relative to central_widget (which fills the window)
        self.speaker_label.move(self.central_widget.width() - 50, self.central_widget.height() - 30)
        self.speaker_label.raise_() # Ensure it stays on top during resize
        
        print(f"DEBUG: Window: {self.width()}x{self.height()}")
        print(f"DEBUG: Central: {self.central_widget.geometry()}")
        print(f"DEBUG: TextEdit: {self.text_edit.geometry()}")
        print(f"DEBUG: Viewport: {self.text_edit.viewport().geometry()}")
        
        super().resizeEvent(event)

    def center_dialog(self, dialog):
        dialog.adjustSize()
        # Calculate center of parent
        parent_geo = self.geometry()
        dialog_geo = dialog.geometry()
        
        # Center dialog on parent
        x = parent_geo.center().x() - dialog_geo.width() // 2
        y = parent_geo.center().y() - dialog_geo.height() // 2
        
        dialog.move(x, y)

    def show_message(self, title, text, icon=None): # icon arg kept for compatibility but unused
        dialog = StyledDialog(title, text, ["确定"], self)
        self.center_dialog(dialog)
        dialog.exec()

    def log_message(self, message):
        self.logs.append(message)
        print(message)

    def show_logs(self):
        log_text = "\n".join(self.logs) if self.logs else "暂无日志"
        dialog = LogDialog(log_text, self)
        self.center_dialog(dialog)
        dialog.exec()

    # ... (toggle_playback, stop_playback, on_playback_finished remain unchanged)

    def configure_api_key(self):
        try:
            self.activateWindow()
            text, ok = QInputDialog.getText(self, "配置 API Key", "请输入 MiniMax API Key:")
            if ok and text:
                self.api_key = text.strip()
                self.show_message("成功", "API Key 已保存!")
        except Exception as e:
            self.log_message(f"配置 Key 错误: {e}")

    def clone_voice(self):
        try:
            if not self.api_key:
                self.show_message("缺少 API Key", "请先配置 API Key。")
                self.configure_api_key()
                if not self.api_key: return

            file_path, _ = QFileDialog.getOpenFileName(self, "选择音频文件", "", "Audio Files (*.mp3 *.wav)")
            if not file_path:
                return

            upload_url = 'https://api.minimax.chat/v1/files/upload'
            headers = {'Authorization': f"Bearer {self.api_key}"}
            data = {'purpose': 'voice_clone'}
            files = {'file': open(file_path, 'rb')}
            
            response = requests.post(upload_url, headers=headers, data=data, files=files)
            if response.status_code != 200:
                raise Exception(f"上传失败: {response.text}")
            
            file_id = response.json().get("file", {}).get("file_id")
            if not file_id:
                raise Exception("无法获取 file_id")

            clone_url = "https://api.minimax.chat/v1/voice_clone"
            voice_id_input, ok = QInputDialog.getText(self, "设置 Voice ID", "请输入音色名称 (Voice ID):")
            if not ok or not voice_id_input: return
            
            payload = {
                "file_id": file_id,
                "voice_id": voice_id_input,
                "model": "speech-02-hd" 
            }
            headers['content-type'] = 'application/json'
            
            response = requests.post(clone_url, headers=headers, json=payload)
            trace_id = response.headers.get('Trace-ID', 'N/A')
            self.log_message(f"克隆音色 Trace-ID: {trace_id}")
            
            if response.status_code == 200:
                self.voice_id = voice_id_input
                self.show_message("成功", f"音色克隆成功!\nVoice ID: {self.voice_id}\nTrace ID: {trace_id}")
            else:
                raise Exception(f"克隆失败: {response.text}")

        except Exception as e:
            self.log_message(f"克隆错误: {e}")
            self.show_message("错误", str(e))

    def synthesize_book(self):
        try:
            if not self.api_key:
                self.show_message("缺少 API Key", "请先配置 API Key。")
                self.configure_api_key()
                if not self.api_key: return

            if not self.voice_id:
                text, ok = QInputDialog.getText(self, "缺少 Voice ID", "请输入 Voice ID (或取消以进行克隆):")
                if ok and text:
                    self.voice_id = text.strip()
                else:
                    self.clone_voice()
                    if not self.voice_id: return

            # Ask user: Beginning or Set Position?
            dialog = StyledDialog("开始播放", "请选择播放起始位置:", ["从头开始", "设置开始位置", "取消"], self)
            self.center_dialog(dialog)
            dialog.exec()
            
            if dialog.clicked_btn_text == "从头开始":
                # Start from 0
                self.start_synthesis_from_text(self.text_edit.toPlainText())
            elif dialog.clicked_btn_text == "设置开始位置":
                # Enter selection mode
                self.waiting_for_start_pos = True
                self.speaker_label.show() # Show icon for selection
                self.speaker_label.setText("✅")
                self.speaker_label.setStyleSheet("color: blue; font-size: 20px;")
                self.speaker_label.raise_() # Ensure visible
                self.show_message("设置位置", "请点击文本设置光标位置，然后点击右下角的 ✅ 开始播放。")
            else:
                return # Cancel
            
        except Exception as e:
            self.log_message(f"合成错误: {e}")
            self.show_message("错误", f"合成错误: {e}")
            self.stop_playback()

    def start_synthesis_from_cursor(self):
        cursor = self.text_edit.textCursor()
        start_pos = cursor.position()
        self.log_message(f"从光标位置开始播放 (位置: {start_pos})")
        text_to_read = self.text_edit.toPlainText()[start_pos:]
        self.start_synthesis_from_text(text_to_read)

    def start_synthesis_from_text(self, text_to_read):
        try:
            try:
                payload = jwt.decode(self.api_key, options={"verify_signature": False})
                group_id = payload.get("GroupID")
                if not group_id:
                    raise Exception("无法从 API Key 中提取 GroupID")
            except Exception as e:
                self.show_message("错误", f"无效的 API Key: {e}")
                return

            if not text_to_read.strip():
                self.show_message("提示", "没有可播放的文本")
                self.on_playback_finished()
                return

            self.speaker_label.show() # Show icon
            self.speaker_label.setText("⏸️") # Show Pause
            self.speaker_label.setStyleSheet("color: green; font-size: 20px;")
            self.speaker_label.raise_() # Ensure visible
            
            self.tts_manager.start_synthesis(text_to_read, self.api_key, group_id, self.voice_id)
        except Exception as e:
             self.log_message(f"启动错误: {e}")
             self.stop_playback()
from PyQt6.QtCore import Qt, QPoint, QThread, pyqtSignal, QObject, QMutex
from PyQt6.QtGui import QAction, QFont, QColor, QPalette, QCursor, QPainter, QPen, QTextCursor
from PyQt6.QtMultimedia import QAudioSink, QAudioFormat, QMediaDevices, QAudio

# ... (rest of imports)

# Try to import ebooklib
try:
    import ebooklib
    from ebooklib import epub
    from bs4 import BeautifulSoup
except ImportError:
    epub = None
    BeautifulSoup = None

# --- Worker for Single Request ---
class TTSRequestWorker(QThread):
    finished_signal = pyqtSignal(int, bytes, str) # index, audio_bytes, trace_id
    error_signal = pyqtSignal(int, str) # index, error_msg

    def __init__(self, index, text, api_key, group_id, voice_id, model):
        super().__init__()
        self.index = index
        self.text = text
        self.api_key = api_key
        self.group_id = group_id
        self.voice_id = voice_id
        self.model = model

    def run(self):
        url = f"https://api.minimax.chat/v1/t2a_v2?GroupId={self.group_id}"
        headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json'
        }
        
        payload = {
            "text": self.text,
            "model": "speech-2.6-hd", # Updated model
            "stream": False,
            "voice_setting": {
                "voice_id": self.voice_id,
                "speed": 1.0,
                "vol": 1
            },
            "audio_setting": {
                "channel": 1,
                "format": "pcm",
                "sample_rate": 44100 # Updated sample rate
            }
        }

        try:
            response = requests.post(url, headers=headers, json=payload, timeout=60) # Increased timeout for HD
            trace_id = response.headers.get('Trace-Id', 'N/A')
            
            if response.status_code == 200:
                data = response.json()
                if 'data' in data and 'audio' in data['data']:
                    audio_hex = data['data']['audio']
                    audio_bytes = bytes.fromhex(audio_hex)
                    self.finished_signal.emit(self.index, audio_bytes, trace_id)
                else:
                    self.error_signal.emit(self.index, f"API Error: {data}")
            else:
                self.error_signal.emit(self.index, f"API Error: {response.status_code} - {response.text}")
        except Exception as e:
            self.error_signal.emit(self.index, f"Request Error: {str(e)}")

# --- Log Dialog ---
class LogDialog(QDialog):
    def __init__(self, logs, parent=None):
        super().__init__(parent)
        self.setWindowTitle("日志 (Logs)")
        self.resize(500, 200) # Reduced height
        
        layout = QVBoxLayout(self)
        self.text_edit = QTextEdit(self)
        self.text_edit.setReadOnly(True)
        self.text_edit.setPlainText(logs)
        layout.addWidget(self.text_edit)

# --- TTS Manager ---
class TTSManager(QObject):
    log_signal = pyqtSignal(str)
    playback_finished_signal = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.api_key = None
        self.group_id = None
        self.voice_id = None
        self.sentences = []
        self.current_index = 0
        self.is_playing = False
        self.is_paused = False # New flag
        self.is_playing_sentence = False 
        self.worker = None
        self.audio_cache = {} # Cache for audio bytes
        
        # Audio Device
        self.audio_format = QAudioFormat()
        self.audio_format.setSampleRate(44100)
        self.audio_format.setChannelCount(1)
        self.audio_format.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        self.audio_sink = QAudioSink(QMediaDevices.defaultAudioOutput(), self.audio_format)
        self.audio_sink.setBufferSize(10 * 1024 * 1024) 
        self.audio_device = None
        self.audio_sink.stateChanged.connect(self.on_audio_state_changed)

    def start_synthesis(self, text, api_key, group_id, voice_id):
        self.stop(emit_signal=False) # Don't emit finished signal, we are just restarting
        
        self.api_key = api_key
        self.group_id = group_id
        self.voice_id = voice_id
        self.audio_cache = {} # Clear cache on new start
        
        self.sentences = self.split_text(text)
        if not self.sentences:
            self.log_signal.emit("没有可合成的文本")
            # If no text, we SHOULD emit finished to hide icon
            self.playback_finished_signal.emit()
            return

        self.log_signal.emit(f"开始合成，共 {len(self.sentences)} 句 (串行模式)")
        
        self.current_index = 0
        self.is_playing = True
        self.is_paused = False
        self.is_playing_sentence = False
        
        # Start Audio Device
        if self.audio_sink.state() == QAudio.State.ActiveState:
            self.audio_sink.stop()
        self.audio_sink.reset()
        
        self.audio_device = self.audio_sink.start()
        if not self.audio_device:
             self.log_signal.emit("无法启动音频设备")
             self.is_playing = False
             self.playback_finished_signal.emit() # Emit finished if failed
             return
        
        # Start first request
        self.request_sentence(self.current_index)

    def pause(self):
        if not self.is_playing: return
        self.is_playing = False
        self.is_paused = True
        self.log_signal.emit("暂停播放")
        
        # Stop audio
        self.audio_sink.stop()
        
        # Stop worker
        if self.worker:
            if self.worker.isRunning():
                self.worker.terminate()
                self.worker.wait()
            self.worker.deleteLater()
            self.worker = None

    def resume(self):
        if not self.is_paused: return
        self.is_playing = True
        self.is_paused = False
        self.log_signal.emit(f"恢复播放 (从第 {self.current_index + 1} 句开始)")
        
        # Restart audio device
        self.audio_sink.reset()
        self.audio_device = self.audio_sink.start()
        
        # Re-request current sentence
        self.request_sentence(self.current_index)

    def split_text(self, text):
        parts = re.split(r'([。！？.!?\n]+)', text)
        sentences = []
        current = ""
        for part in parts:
            current += part
            if re.search(r'[。！？.!?\n]+', part):
                if current.strip():
                    sentences.append(current.strip())
                current = ""
        if current.strip():
            sentences.append(current.strip())
        return sentences

    def request_sentence(self, index):
        if not self.is_playing or index >= len(self.sentences):
            return

        # Check cache first
        if index in self.audio_cache:
            self.log_signal.emit(f"命中缓存: 第 {index+1} 句")
            # Use QTimer to simulate async finish to avoid recursion depth issues or blocking
            # But direct call is fine for now as it just writes to buffer
            self.on_request_finished(index, self.audio_cache[index], "CACHE")
            return

        text = self.sentences[index]
        self.log_signal.emit(f"正在请求第 {index+1} 句...")
        
        self.worker = TTSRequestWorker(index, text, self.api_key, self.group_id, self.voice_id, "speech-2.6-hd")
        self.worker.finished_signal.connect(self.on_request_finished)
        self.worker.error_signal.connect(self.on_request_error)
        self.worker.start()

    def on_request_finished(self, index, audio_bytes, trace_id):
        if not self.is_playing: return
        
        if trace_id != "CACHE":
            self.log_signal.emit(f"第 {index+1} 句合成完成 (Trace: {trace_id})，开始播放")
            # Store in cache
            self.audio_cache[index] = audio_bytes
            # Cleanup old cache (keep last 3)
            keys_to_remove = [k for k in self.audio_cache if k < index - 3]
            for k in keys_to_remove:
                del self.audio_cache[k]
        
        # Cleanup worker
        if self.worker:
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
        
        # Play audio
        if audio_bytes:
            self.is_playing_sentence = True 
            written = self.audio_device.write(audio_bytes)
            if written < len(audio_bytes):
                self.log_signal.emit(f"警告: 音频缓冲区溢出 ({written}/{len(audio_bytes)} bytes written)")
        else:
            # Skip if empty
            self.current_index += 1
            self.request_sentence(self.current_index)

    def on_request_error(self, index, error_msg):
        self.log_signal.emit(f"第 {index+1} 句错误: {error_msg}")
        
        if self.worker:
            self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
            
        # Skip to next
        self.current_index += 1
        self.request_sentence(self.current_index)

    def on_audio_state_changed(self, state):
        # When audio sink becomes Idle, it means the current chunk finished playing
        if state == QAudio.State.IdleState and self.is_playing:
            if self.is_playing_sentence:
                # Only advance if we were actually playing something
                self.is_playing_sentence = False
                self.current_index += 1
                
                if self.current_index >= len(self.sentences):
                     self.log_signal.emit("播放结束")
                     self.stop()
                     self.playback_finished_signal.emit()
                else:
                    self.request_sentence(self.current_index)

    def stop(self, emit_signal=True):
        self.is_playing = False
        self.is_paused = False
        self.is_playing_sentence = False
        self.audio_sink.stop()
        self.audio_sink.reset()
        
        if self.worker:
            if self.worker.isRunning():
                self.worker.terminate()
                self.worker.wait()
            self.worker.deleteLater()
            self.worker = None
            
        if emit_signal:
            self.playback_finished_signal.emit()

# --- Custom Text Edit ---
class StealthTextEdit(QTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameStyle(0)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Increased padding to prevent text cutoff and icon overlap
        self.setStyleSheet("background: transparent; border: none; padding-top: 30px; padding-left: 10px; padding-right: 10px; padding-bottom: 40px;")
        self.parent_window = parent
        self.drag_start_pos = None
        self.window_start_pos = None
        self.is_dragging_window = False

    def contextMenuEvent(self, event):
        if self.parent_window:
            self.parent_window.contextMenuEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_start_pos = event.globalPosition().toPoint()
            if self.parent_window:
                self.window_start_pos = self.parent_window.pos()
            
            cursor = self.cursorForPosition(event.pos())
            block = cursor.block()
            if cursor.atEnd() and not self.document().isEmpty():
                 self.is_dragging_window = True
            
            if event.pos().y() < 30 or event.pos().x() < 10 or event.pos().x() > self.width() - 10:
                self.is_dragging_window = True
            else:
                self.is_dragging_window = False
                
            # Allow setting cursor
            self.setTextCursor(cursor)
                
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.is_dragging_window and (event.buttons() & Qt.MouseButton.LeftButton):
            if self.drag_start_pos and self.window_start_pos:
                delta = event.globalPosition().toPoint() - self.drag_start_pos
                if self.parent_window:
                    self.parent_window.move(self.window_start_pos + delta)
                return 
        
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.is_dragging_window = False
        super().mouseReleaseEvent(event)

        
class StealthReader(QMainWindow):
    def __init__(self):
        super().__init__()
        
        self.setWindowTitle("Stealth Reader")
        self.setGeometry(100, 100, 600, 150) # Reduced height by approx 2/3
        
        # --- Stealth & Transparency Setup ---
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        
        # --- UI Components ---
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        self.layout = QVBoxLayout(self.central_widget)
        self.layout.setContentsMargins(2, 2, 2, 2)
        
        # Use Custom Text Edit
        self.text_edit = StealthTextEdit(self)
        self.text_edit.setPlainText("右键点击打开文件...")
        
        self.layout.addWidget(self.text_edit)
        
        # --- Playback Control Icon ---
        # Parent to central_widget to ensure it can be raised above text_edit
        self.speaker_label = QLabel("⏸️", self.central_widget) 
        self.speaker_label.setStyleSheet("color: gray; font-size: 20px;")
        self.speaker_label.move(self.width() - 50, self.height() - 30)
        self.speaker_label.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
        self.speaker_label.mousePressEvent = self.toggle_playback
        self.speaker_label.hide() # Hidden by default
        
        # --- State ---
        self.content = ""
        self.old_pos = None
        self.resizing = False
        self.resize_margin = 20
        self.api_key = None
        self.voice_id = None
        self.logs = []
        self.waiting_for_start_pos = False
        
        # TTS Manager
        self.tts_manager = TTSManager()
        self.tts_manager.log_signal.connect(self.log_message)
        self.tts_manager.playback_finished_signal.connect(self.on_playback_finished)
        
        # Initial Font
        self.current_font_size = 18
        self.current_font_family = "Helvetica"
        self.current_font_weight = QFont.Weight.Normal
        self.text_color = QColor("black")
        self.update_font()

    def resizeEvent(self, event):
        # Position relative to central_widget (which fills the window)
        self.speaker_label.move(self.central_widget.width() - 50, self.central_widget.height() - 30)
        self.speaker_label.raise_() # Ensure it stays on top during resize
        super().resizeEvent(event)

    def show_message(self, title, text, icon=QMessageBox.Icon.Information):
        msg = StyledDialog(title, text, ["确定"], self)
        msg.exec()

    def log_message(self, message):
        self.logs.append(message)
        print(message)

    def show_logs(self):
        log_text = "\n".join(self.logs) if self.logs else "暂无日志"
        dialog = LogDialog(log_text, self)
        dialog.exec()

    def toggle_playback(self, event):
        if self.waiting_for_start_pos:
            # User confirmed start position
            self.waiting_for_start_pos = False
            self.start_synthesis_from_cursor()
        elif self.tts_manager.is_playing:
            # Currently playing, so Pause
            self.tts_manager.pause()
            self.speaker_label.setText("▶️") # Show Play icon
            self.speaker_label.setStyleSheet("color: blue; font-size: 20px;")
            self.speaker_label.raise_()
        elif self.tts_manager.is_paused:
            # Currently paused, so Resume
            self.tts_manager.resume()
            self.speaker_label.setText("⏸️") # Show Pause icon
            self.speaker_label.setStyleSheet("color: green; font-size: 20px;")
            self.speaker_label.raise_()
        else:
            # Not playing or paused (Stopped), start new
            self.synthesize_book()

    def stop_playback(self):
        self.waiting_for_start_pos = False
        self.tts_manager.stop()
        self.on_playback_finished()

    def on_playback_finished(self):
        self.speaker_label.hide() # Hide when finished

    def configure_api_key(self):
        try:
            self.activateWindow()
            text, ok = QInputDialog.getText(self, "配置 API Key", "请输入 MiniMax API Key:")
            if ok and text:
                self.api_key = text.strip()
                self.show_message("成功", "API Key 已保存!", QMessageBox.Icon.Information)
        except Exception as e:
            self.log_message(f"配置 Key 错误: {e}")

    def clone_voice(self):
        try:
            if not self.api_key:
                self.show_message("缺少 API Key", "请先配置 API Key。", QMessageBox.Icon.Warning)
                self.configure_api_key()
                if not self.api_key: return

            file_path, _ = QFileDialog.getOpenFileName(self, "选择音频文件", "", "Audio Files (*.mp3 *.wav)")
            if not file_path:
                return

            upload_url = 'https://api.minimax.chat/v1/files/upload'
            headers = {'Authorization': f"Bearer {self.api_key}"}
            data = {'purpose': 'voice_clone'}
            files = {'file': open(file_path, 'rb')}
            
            response = requests.post(upload_url, headers=headers, data=data, files=files)
            if response.status_code != 200:
                raise Exception(f"上传失败: {response.text}")
            
            file_id = response.json().get("file", {}).get("file_id")
            if not file_id:
                raise Exception("无法获取 file_id")

            clone_url = "https://api.minimax.chat/v1/voice_clone"
            voice_id_input, ok = QInputDialog.getText(self, "设置 Voice ID", "请输入音色名称 (Voice ID):")
            if not ok or not voice_id_input: return
            
            payload = {
                "file_id": file_id,
                "voice_id": voice_id_input,
                "model": "speech-02-hd" 
            }
            headers['content-type'] = 'application/json'
            
            response = requests.post(clone_url, headers=headers, json=payload)
            trace_id = response.headers.get('Trace-ID', 'N/A')
            self.log_message(f"克隆音色 Trace-ID: {trace_id}")
            
            if response.status_code == 200:
                self.voice_id = voice_id_input
                self.show_message("成功", f"音色克隆成功!\nVoice ID: {self.voice_id}\nTrace ID: {trace_id}", QMessageBox.Icon.Information)
            else:
                raise Exception(f"克隆失败: {response.text}")

        except Exception as e:
            self.log_message(f"克隆错误: {e}")
            self.show_message("错误", str(e), QMessageBox.Icon.Critical)

    def synthesize_book(self):
        try:
            if not self.api_key:
                self.show_message("缺少 API Key", "请先配置 API Key。", QMessageBox.Icon.Warning)
                self.configure_api_key()
                if not self.api_key: return

            if not self.voice_id:
                text, ok = QInputDialog.getText(self, "缺少 Voice ID", "请输入 Voice ID (或取消以进行克隆):")
                if ok and text:
                    self.voice_id = text.strip()
                else:
                    self.clone_voice()
                    if not self.voice_id: return

            # Ask user: Beginning or Set Position?
            dialog = StyledDialog("开始播放", "请选择播放起始位置:", ["从头开始", "设置开始位置", "取消"], self)
            dialog.exec()
            
            if dialog.clicked_btn_text == "从头开始":
                # Start from 0
                self.start_synthesis_from_text(self.text_edit.toPlainText())
            elif dialog.clicked_btn_text == "设置开始位置":
                # Enter selection mode
                self.waiting_for_start_pos = True
                self.speaker_label.show() # Show icon for selection
                self.speaker_label.setText("✅")
                self.speaker_label.setStyleSheet("color: blue; font-size: 20px;")
                self.speaker_label.raise_() # Ensure visible
                self.show_message("设置位置", "请点击文本设置光标位置，然后点击右下角的 ✅ 开始播放。", QMessageBox.Icon.Information)
            else:
                return # Cancel
            
        except Exception as e:
            self.log_message(f"合成错误: {e}")
            self.show_message("错误", f"合成错误: {e}", QMessageBox.Icon.Critical)
            self.stop_playback()

    def start_synthesis_from_cursor(self):
        cursor = self.text_edit.textCursor()
        start_pos = cursor.position()
        self.log_message(f"从光标位置开始播放 (位置: {start_pos})")
        text_to_read = self.text_edit.toPlainText()[start_pos:]
        self.start_synthesis_from_text(text_to_read)

    def start_synthesis_from_text(self, text_to_read):
        try:
            try:
                payload = jwt.decode(self.api_key, options={"verify_signature": False})
                group_id = payload.get("GroupID")
                if not group_id:
                    raise Exception("无法从 API Key 中提取 GroupID")
            except Exception as e:
                self.show_message("错误", f"无效的 API Key: {e}", QMessageBox.Icon.Critical)
                return

            if not text_to_read.strip():
                self.show_message("提示", "没有可播放的文本", QMessageBox.Icon.Information)
                self.on_playback_finished()
                return

            self.speaker_label.show() # Show icon
            self.speaker_label.setText("⏸️") # Show Pause
            self.speaker_label.setStyleSheet("color: green; font-size: 20px;")
            self.speaker_label.raise_() # Ensure visible
            
            self.tts_manager.start_synthesis(text_to_read, self.api_key, group_id, self.voice_id)
        except Exception as e:
             self.log_message(f"启动错误: {e}")
             self.stop_playback()

    def update_font(self):
        font = QFont(self.current_font_family, self.current_font_size)
        font.setWeight(self.current_font_weight)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        self.text_edit.setFont(font)
        
        # Update color via stylesheet for QTextEdit to ensure transparency
        # Or use QPalette. QTextEdit transparency can be tricky.
        # setStyleSheet("background: transparent; color: ...") is safest.
        
        color_name = self.text_color.name()
        # Handle alpha if needed, but name() usually gives hex.
        # If alpha is set, we need rgba.
        r, g, b, a = self.text_color.red(), self.text_color.green(), self.text_color.blue(), self.text_color.alpha()
        css_color = f"rgba({r}, {g}, {b}, {a/255.0})"
        
        # Add padding to fix text cutoff
        self.text_edit.setStyleSheet(f"""
            QTextEdit {{
                background: transparent;
                color: {css_color};
                border: none;
                padding: 2px;
            }}
        """)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        
        pen = QPen(self.text_color)
        pen.setWidth(2)
        painter.setPen(pen)
        
        w = self.width()
        h = self.height()
        spacing = 4
        
        for i in range(3):
            offset = i * spacing
            painter.drawLine(w - 4 - offset, h - 4, w - 4, h - 4 - offset)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if (event.position().x() > self.width() - self.resize_margin and 
                event.position().y() > self.height() - self.resize_margin):
                self.resizing = True
                self.old_pos = event.globalPosition().toPoint()
            else:
                self.resizing = False
                self.old_pos = event.globalPosition().toPoint()
        
        # Pass event to text edit if not resizing? 
        # QTextEdit handles its own mouse events. 
        # But since we are in main window, we need to handle drag if clicked on background?
        # With QTextEdit covering everything, we might lose drag if we click on text.
        # But user wants to select text.
        # So: Dragging window might only work on margins or if we override QTextEdit mouse events.
        # For now, let's assume user drags from edges or we add a title bar? No, frameless.
        # If QTextEdit consumes mouse press, we can't drag.
        # We can install an event filter on QTextEdit to handle drag if no selection is made?
        # Or just drag from the small margins.
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (event.position().x() > self.width() - self.resize_margin and 
            event.position().y() > self.height() - self.resize_margin):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

        if not self.old_pos:
            return

        delta = event.globalPosition().toPoint() - self.old_pos
        
        if self.resizing:
            new_width = max(200, self.width() + delta.x())
            new_height = max(200, self.height() + delta.y())
            self.resize(new_width, new_height)
            self.update()
        else:
            self.move(self.pos() + delta)
            
        self.old_pos = event.globalPosition().toPoint()

    def mouseReleaseEvent(self, event):
        self.old_pos = None
        self.resizing = False
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def contextMenuEvent(self, event):
        context_menu = QMenu(self)
        
        open_action = QAction("打开文件", self)
        open_action.triggered.connect(self.open_file)
        context_menu.addAction(open_action)
        
        context_menu.addSeparator()
        
        sync_action = QAction("同步剪贴板格式", self)
        sync_action.triggered.connect(self.sync_format_from_clipboard)
        context_menu.addAction(sync_action)
        
        context_menu.addSeparator()
        
        listen_menu = context_menu.addMenu("听书")
        
        config_action = QAction("配置 API Key", self)
        config_action.triggered.connect(self.configure_api_key)
        listen_menu.addAction(config_action)
        
        clone_action = QAction("克隆音色", self)
        clone_action.triggered.connect(self.clone_voice)
        listen_menu.addAction(clone_action)
        
        synth_action = QAction("合成有声书", self)
        synth_action.triggered.connect(self.synthesize_book)
        listen_menu.addAction(synth_action)
        
        listen_menu.addSeparator()
        
        log_action = QAction("查看日志", self)
        log_action.triggered.connect(self.show_logs)
        listen_menu.addAction(log_action)
        
        context_menu.addSeparator()
        
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.close)
        context_menu.addAction(quit_action)
        
        context_menu.exec(event.globalPos())

    def sync_format_from_clipboard(self):
        clipboard = QApplication.clipboard()
        mime_data = clipboard.mimeData()
        
        if mime_data.hasHtml():
            html = mime_data.html()
            try:
                soup = BeautifulSoup(html, 'html.parser')
                found_style = False
                is_bold = False
                
                for tag in soup.find_all(['span', 'p', 'font', 'b', 'strong']):
                    if tag.name in ['b', 'strong']:
                        is_bold = True
                        
                    style = tag.get('style')
                    if style:
                        styles = [s.strip() for s in style.split(';') if s.strip()]
                        for s in styles:
                            if ':' in s:
                                key, value = s.split(':', 1)
                                key = key.strip().lower()
                                value = value.strip().replace('"', '').replace("'", "")
                                
                                if key == 'font-family':
                                    if 'SimSun' in value or '宋体' in value:
                                        self.current_font_family = "Songti SC"
                                    elif 'KaiTi' in value or '楷体' in value:
                                        self.current_font_family = "Kaiti SC"
                                    elif 'YaHei' in value or '微软雅黑' in value:
                                        self.current_font_family = "Microsoft YaHei"
                                    else:
                                        self.current_font_family = value
                                    found_style = True
                                    
                                elif key == 'font-size':
                                    if 'pt' in value:
                                        try:
                                            size = float(value.replace('pt', ''))
                                            self.current_font_size = int(size)
                                            found_style = True
                                        except ValueError:
                                            pass
                                            
                                elif key == 'color':
                                    self.text_color = QColor(value)
                                    found_style = True
                                    
                                elif key == 'font-weight':
                                    if 'bold' in value or '700' in value:
                                        is_bold = True

                    if found_style:
                        break
                
                if is_bold:
                    self.current_font_weight = QFont.Weight.Bold
                else:
                    self.current_font_weight = QFont.Weight.Thin
                    
                if found_style:
                    self.update_font()
                else:
                    self.text_edit.setPlainText(self.content + "\n\n[No format found in clipboard]")
            except Exception as e:
                print(f"Clipboard Parse Error: {e}")
        else:
            self.text_edit.setPlainText(self.content + "\n\n[Clipboard does not contain HTML format]")

    def open_file(self):
        try:
            file_path, _ = QFileDialog.getOpenFileName(
                self, "打开电子书", "", "Ebooks (*.txt *.epub);;Text Files (*.txt);;EPUB Files (*.epub)"
            )
            
            if not file_path:
                return
                
            if file_path.lower().endswith('.txt'):
                self.load_txt(file_path)
            elif file_path.lower().endswith('.epub'):
                self.load_epub(file_path)
        except Exception as e:
            print(f"Error opening file: {e}")
            self.text_edit.setPlainText(f"Critical Error: {e}")

    def load_txt(self, path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                text = f.read()
        except UnicodeDecodeError:
            try:
                with open(path, 'r', encoding='gbk') as f:
                    text = f.read()
            except Exception as e:
                self.text_edit.setPlainText(f"Error reading file: {e}")
                return
        except Exception as e:
            self.text_edit.setPlainText(f"Error reading TXT: {e}")
            return
        
        MAX_CHARS = 10000 
        if len(text) > MAX_CHARS:
            self.content = text[:MAX_CHARS] + "\n\n[Content Truncated - File too large for single view]"
        else:
            self.content = text
            
        self.text_edit.setPlainText(self.content)

    def load_epub(self, path):
        if not epub:
            self.text_edit.setPlainText("Error: ebooklib not installed.")
            return

        try:
            book = epub.read_epub(path)
            text_content = []
            for item in book.get_items():
                if item.get_type() == ebooklib.ITEM_DOCUMENT:
                    soup = BeautifulSoup(item.get_content(), 'html.parser')
                    text_content.append(soup.get_text())
            
            full_text = "\n".join(text_content)
            
            MAX_CHARS = 10000
            if len(full_text) > MAX_CHARS:
                self.content = full_text[:MAX_CHARS] + "\n\n[Content Truncated - File too large for single view]"
            else:
                self.content = full_text
                
            self.text_edit.setPlainText(self.content)
        except Exception as e:
            print(f"EPUB Error: {e}")
            self.text_edit.setPlainText(f"Error reading EPUB: {e}")

if __name__ == "__main__":
    try:
        app = QApplication(sys.argv)
        window = StealthReader()
        window.show()
        sys.exit(app.exec())
    except Exception as e:
        print(f"Application Crash: {e}")
