# api/app.py
from flask import Flask, request, jsonify, send_from_directory, render_template, redirect
from flask_cors import CORS
from core.editor import video_editor
from config.settings import OUTPUT_VIDEO_DIR
import os
import uuid
import logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# -------------------------- 关键：显式配置模板目录（解决Flask找不到templates的问题） --------------------------
# 项目根目录（api目录的父目录）
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 显式指定 templates/static 目录在项目根目录（避免默认 static 指到 api/static 导致前端样式/脚本加载失败）
app = Flask(
    __name__,
    template_folder=os.path.join(PROJECT_ROOT, "templates"),
    static_folder=os.path.join(PROJECT_ROOT, "static"),
    static_url_path="/static",
)

# 解决跨域问题
CORS(app)
# 配置最大上传文件大小（100MB，可按需调整）
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024

# -------------------------- 基础配置（解决导入和路径问题） --------------------------
import sys
sys.path.append(PROJECT_ROOT)

# 导入现有可用的工具函数和数据库管理（不依赖被注释的get_unique_filename）
from utils.file import allowed_file, get_abs_path, safe_remove
from utils.ai import deepseek_generate_copies
from utils.baidu_tts import synthesize_speech
from utils.subtitles import generate_srt_items, new_srt_filename, render_srt
from db.manager import db_manager
from config.settings import BASE_DIR, FLASK_HOST, FLASK_PORT, DEBUG
from urllib.parse import unquote
import glob
import datetime
import threading
import time
try:
    import ffmpeg
except Exception:  # ffmpeg-python may not be installed in some envs
    ffmpeg = None
# -------------------------- 定义存储目录并自动创建 --------------------------
# 素材存储目录（视频/音频）
MATERIAL_VIDEO_DIR = os.path.join(BASE_DIR, "uploads/materials/videos")
MATERIAL_AUDIO_DIR = os.path.join(BASE_DIR, "uploads/materials/audios")
# 自动创建不存在的目录
for dir_path in [MATERIAL_VIDEO_DIR, MATERIAL_AUDIO_DIR]:
    if not os.path.exists(dir_path):
        os.makedirs(dir_path)

# -------------------------- 异步任务执行（产品级：避免请求阻塞） --------------------------
_TASK_THREADS = {}
_TASK_LOCK = threading.Lock()


def _run_edit_task(
    task_id: int,
    video_paths: list,
    voice_path: str | None,
    bgm_path: str | None,
    speed: float,
    subtitle_path: str | None = None,
):
    try:
        db_manager.update_task(task_id, status="running", progress=10, error_message=None)
        time.sleep(0.05)
        db_manager.update_task(task_id, progress=25)

        output_path = video_editor.edit(video_paths, voice_path, bgm_path, speed, subtitle_path)
        db_manager.update_task(task_id, progress=90)

        if output_path and os.path.exists(output_path):
            output_filename = os.path.basename(output_path)
            relative_output_path = os.path.relpath(output_path, get_abs_path(""))
            preview_url = f"/uploads/{os.path.relpath(output_path, get_abs_path('uploads'))}"
            db_manager.update_task(
                task_id,
                status="success",
                output_path=relative_output_path,
                output_filename=output_filename,
                preview_url=preview_url,
                progress=100,
                error_message=None,
            )
        else:
            db_manager.update_task(task_id, status="fail", progress=100, error_message="未生成输出文件")
    except Exception as e:
        db_manager.update_task(task_id, status="fail", progress=100, error_message=str(e))
    finally:
        with _TASK_LOCK:
            _TASK_THREADS.pop(task_id, None)

# -------------------------- 页面路由（适配项目根目录的templates） --------------------------
# 首页（上传页面）：渲染项目根目录templates/index.html
@app.route("/")
def index_page():
    try:
        return render_template("index.html")
    except Exception as e:
        return jsonify({"code": 404, "msg": f"加载上传页面失败：{str(e)}，请确认index.html在项目根目录的templates目录"}), 404

# 剪辑页面：渲染项目根目录templates/ai_edit.html
@app.route("/edit")
def edit_page():
    try:
        return render_template("ai_edit.html")
    except Exception as e:
        return jsonify({"code": 404, "msg": f"加载剪辑页面失败：{str(e)}，请确认ai_edit.html在项目根目录的templates目录"}), 404

# -------------------------- AI 向导页面（多步骤） --------------------------
@app.route("/ai")
def ai_wizard_step1_page():
    return redirect("/?view=ai&aiTab=copy")


@app.route("/ai/step2")
def ai_wizard_step2_page():
    return redirect("/?view=ai&aiTab=tts")


@app.route("/ai/step3")
def ai_wizard_step3_page():
    return redirect("/?view=ai&aiTab=edit")

# -------------------------- 素材上传接口（无依赖 get_unique_filename） --------------------------
@app.route("/api/ai/copy/generate", methods=["POST"])
def ai_copy_generate():
    data = request.get_json(silent=True) or {}
    theme = (data.get("theme") or "").strip()
    keywords = (data.get("keywords") or "").strip()
    reference = (data.get("reference") or data.get("ref") or "").strip()
    count = data.get("count", 3)
    model = (data.get("model") or "").strip() or None

    if not theme:
        return jsonify({"code": 400, "msg": "theme 不能为空"}), 400

    try:
        count = int(count)
    except Exception:
        count = 3
    count = max(1, min(count, 10))

    try:
        result = deepseek_generate_copies(
            theme=theme,
            keywords=keywords,
            reference=reference,
            count=count,
            model=model,
        )
        return jsonify({"code": 200, "msg": "生成成功", "data": result})
    except Exception as e:
        logger.exception("AI copy generate failed")
        return jsonify({"code": 500, "msg": f"生成失败：{e}"}), 500


@app.route("/api/ai/tts/voices", methods=["GET"])
def ai_tts_voices():
    # 百度 per 取值参考官方文档；这里提供常用中文音色的基础映射
    voices = [
        {"id": 0, "key": "female", "name": "标准女声"},
        {"id": 1, "key": "male", "name": "标准男声"},
        {"id": 3, "key": "duyy", "name": "度逍遥（情感男声）"},
        {"id": 4, "key": "duya", "name": "度丫丫（童声）"},
    ]
    return jsonify({"code": 200, "msg": "ok", "data": voices})


@app.route("/api/ai/tts/synthesize", methods=["POST"])
def ai_tts_synthesize():
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    voice = data.get("voice", 0)
    speed = data.get("speed", 5)
    pitch = data.get("pitch", 5)
    volume = data.get("volume", 5)
    persist = data.get("persist") is True

    if not text:
        return jsonify({"code": 400, "msg": "text 不能为空"}), 400

    # 兼容：前端传 key
    voice_map = {"female": 0, "male": 1, "duyy": 3, "kid": 4, "duya": 4}
    if isinstance(voice, str):
        voice = voice_map.get(voice.strip(), voice)

    try:
        audio_bytes = synthesize_speech(
            text=text,
            voice=voice,
            speed=speed,
            pitch=pitch,
            volume=volume,
            audio_format="mp3",
        )
    except Exception as e:
        logger.exception("TTS synthesize failed")
        return jsonify({"code": 500, "msg": f"TTS 合成失败：{e}"}), 500

    # 写入 uploads/tts，前端可直接预览；如 persist=true 再写入 materials 并入库
    tts_dir = os.path.join(BASE_DIR, "uploads", "tts")
    os.makedirs(tts_dir, exist_ok=True)
    tmp_name = f"tts_{uuid.uuid4().hex}.mp3"
    tmp_path = os.path.join(tts_dir, tmp_name)
    try:
        with open(tmp_path, "wb") as f:
            f.write(audio_bytes)
    except Exception as e:
        return jsonify({"code": 500, "msg": f"保存音频失败：{e}"}), 500

    rel_path = os.path.relpath(tmp_path, BASE_DIR).replace(os.sep, "/")
    preview_url = f"/uploads/{os.path.relpath(tmp_path, get_abs_path('uploads')).replace(os.sep,'/')}"

    material_id = None
    if persist:
        # 迁移到 materials/audios 并入库，避免和临时目录混用
        save_dir = MATERIAL_AUDIO_DIR
        os.makedirs(save_dir, exist_ok=True)
        final_name = f"{uuid.uuid4().hex}.mp3"
        final_path = os.path.join(save_dir, final_name)
        try:
            os.replace(tmp_path, final_path)
            rel_path = os.path.relpath(final_path, BASE_DIR).replace(os.sep, "/")
            preview_url = f"/uploads/{os.path.relpath(final_path, get_abs_path('uploads')).replace(os.sep,'/')}"
            size = None
            try:
                size = os.path.getsize(final_path)
            except Exception:
                size = None
            material_id = db_manager.add_material(
                f"TTS_{final_name}",
                rel_path,
                "audio",
                duration=None,
                width=None,
                height=None,
                size=size,
            )
            if not material_id:
                safe_remove(final_path)
                return jsonify({"code": 500, "msg": "TTS 已生成但入库失败（DB写入失败）"}), 500
        except Exception as e:
            logger.exception("Persist TTS failed")
            safe_remove(final_path)
            return jsonify({"code": 500, "msg": f"TTS 入库失败：{e}"}), 500

    return jsonify(
        {
            "code": 200,
            "msg": "ok",
            "data": {
                "preview_url": preview_url,
                "path": rel_path,
                "material_id": material_id,
            },
        }
    )


@app.route("/api/ai/subtitle/srt", methods=["POST"])
def ai_subtitle_srt():
    """
    Generate SRT subtitles based on the script text and the TTS audio duration.
    This gives "good enough" sync without word-level alignment.
    """
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    audio_material_id = data.get("audio_material_id")

    if not text:
        return jsonify({"code": 400, "msg": "text 不能为空"}), 400
    if audio_material_id is None:
        return jsonify({"code": 400, "msg": "audio_material_id 不能为空（用于取配音时长）"}), 400

    try:
        audio_material_id = int(audio_material_id)
    except Exception:
        return jsonify({"code": 400, "msg": "audio_material_id 必须是整数"}), 400

    mat = db_manager.get_material(audio_material_id)
    if not mat or mat.get("type") != "audio":
        return jsonify({"code": 400, "msg": "audio_material_id 不存在或类型不是 audio"}), 400

    abs_audio = get_abs_path(mat["path"])
    if not os.path.isfile(abs_audio):
        return jsonify({"code": 400, "msg": f"音频文件不存在：{mat['path']}"}), 400

    if ffmpeg is None:
        return jsonify({"code": 500, "msg": "缺少 ffmpeg-python，无法获取音频时长"}), 500

    try:
        probe = ffmpeg.probe(abs_audio)
        fmt = probe.get("format") or {}
        duration = float(fmt.get("duration") or 0.0)
    except Exception as e:
        return jsonify({"code": 500, "msg": f"获取音频时长失败：{e}"}), 500

    if duration <= 0:
        return jsonify({"code": 500, "msg": "音频时长无效，无法生成字幕"}), 500

    try:
        items = generate_srt_items(text=text, total_duration_sec=duration)
        srt_text = render_srt(items)
    except Exception as e:
        return jsonify({"code": 500, "msg": f"生成字幕失败：{e}"}), 500

    sub_dir = os.path.join(BASE_DIR, "uploads", "subtitles")
    os.makedirs(sub_dir, exist_ok=True)
    name = new_srt_filename("tts")
    abs_path = os.path.join(sub_dir, name)
    try:
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(srt_text)
    except Exception as e:
        return jsonify({"code": 500, "msg": f"保存字幕失败：{e}"}), 500

    rel_path = os.path.relpath(abs_path, BASE_DIR).replace(os.sep, "/")
    preview_url = f"/uploads/{os.path.relpath(abs_path, get_abs_path('uploads')).replace(os.sep,'/')}"

    return jsonify(
        {
            "code": 200,
            "msg": "ok",
            "data": {"path": rel_path, "preview_url": preview_url, "duration": duration},
        }
    )


@app.route("/api/material/upload", methods=["POST"])
def upload_material():
    # 1. 检查是否有文件上传
    if "file" not in request.files:
        return jsonify({"code": 400, "msg": "未选择文件"}), 400

    file = request.files["file"]
    if file.filename.strip() == "":
        return jsonify({"code": 400, "msg": "文件名不能为空"}), 400

    # 2. 校验文件类型并确定存储目录
    filename = file.filename
    file_type = None
    save_dir = None
    if allowed_file(filename, "video"):
        file_type = "video"
        save_dir = MATERIAL_VIDEO_DIR
    elif allowed_file(filename, "audio"):
        file_type = "audio"
        save_dir = MATERIAL_AUDIO_DIR
    else:
        return jsonify({"code": 400, "msg": "不支持的文件类型，仅支持视频(mp4/avi/mov)、音频(mp3/wav/flac)"}), 400

    # 3. 生成唯一文件名（内置uuid逻辑，不依赖utils/file.py的注释函数）
    ext = os.path.splitext(filename)[-1].lower()
    unique_filename = str(uuid.uuid4()) + ext
    save_path = os.path.join(save_dir, unique_filename)

    # 4. 保存文件
    try:
        file.save(save_path)
    except Exception as e:
        return jsonify({"code": 500, "msg": f"文件保存失败：{str(e)}"}), 500

    # 4.1 提取元数据（产品级：落库时长/分辨率/大小；失败不阻断上传）
    duration = None
    width = None
    height = None
    size = None
    try:
        size = os.path.getsize(save_path)
    except Exception:
        size = None

    if ffmpeg is not None:
        try:
            probe = ffmpeg.probe(save_path)
            fmt = probe.get("format") or {}
            if fmt.get("duration") is not None:
                duration = float(fmt["duration"])
            streams = probe.get("streams") or []
            if file_type == "video":
                v = next((s for s in streams if s.get("codec_type") == "video"), None)
                if v:
                    width = int(v.get("width")) if v.get("width") is not None else None
                    height = int(v.get("height")) if v.get("height") is not None else None
                    if duration is None and v.get("duration") is not None:
                        duration = float(v["duration"])
            else:
                a = next((s for s in streams if s.get("codec_type") == "audio"), None)
                if a and duration is None and a.get("duration") is not None:
                    duration = float(a["duration"])
        except Exception as e:
            logger.info(f"ffprobe 元数据提取失败（忽略）：{e}")

    # 5. 写入数据库（存储相对路径，避免迁移问题）
    relative_path = os.path.relpath(save_path, BASE_DIR).replace(os.sep, "/")
    mat_id = db_manager.add_material(
        filename,
        relative_path,
        file_type,
        duration=duration,
        width=width,
        height=height,
        size=size,
    )
    if not mat_id:
        # 数据库写入失败，安全删除已保存文件
        safe_remove(save_path)
        return jsonify({"code": 500, "msg": "数据库写入失败"}), 500

    # 6. 返回成功响应
    return jsonify({
        "code": 200,
        "msg": "上传成功",
        "data": {
            "material_id": mat_id,
            "name": filename,
            "target_name": unique_filename,
            "path": relative_path,
            "type": file_type
        }
    })

@app.route("/api/materials", methods=["GET"])
def get_materials():
    try:
        # 从数据库中查询所有素材（需确保db_manager有对应的查询方法）
        materials = db_manager.get_all_materials()
        # 格式化返回数据（包含id、name、path、type、create_time等字段）
        return jsonify({
            "code": 200,
            "msg": "获取素材列表成功",
            "data": materials
        })
    except Exception as e:
        return jsonify({
            "code": 500,
            "msg": f"获取素材列表失败：{str(e)}"
        }), 500


@app.route("/api/materials/clear", methods=["POST"])
def clear_materials():
    data = request.get_json(silent=True) or {}
    if data.get("confirm") is not True:
        return jsonify({"code": 400, "msg": "请传入 confirm=true 以确认清空操作"}), 400

    deleted_files = 0
    delete_errors = []

    for dir_path in [MATERIAL_VIDEO_DIR, MATERIAL_AUDIO_DIR]:
        try:
            if not os.path.isdir(dir_path):
                continue
            for path in glob.glob(os.path.join(dir_path, "*")):
                try:
                    if os.path.isfile(path):
                        os.remove(path)
                        deleted_files += 1
                except Exception as e:
                    delete_errors.append(f"{path}: {e}")
        except Exception as e:
            delete_errors.append(f"{dir_path}: {e}")

    deleted_rows = 0
    try:
        deleted_rows = db_manager.clear_materials()
    except Exception as e:
        return jsonify({"code": 500, "msg": f"清空数据库素材记录失败：{e}"}), 500

    return jsonify({
        "code": 200,
        "msg": "清空完成",
        "data": {
            "deleted_files": deleted_files,
            "deleted_db_rows": deleted_rows,
            "delete_errors": delete_errors
        }
    })


# -------------------------- 可选：静态资源访问（用于视频/图片预览） --------------------------
@app.route("/uploads/<path:filename>")
def serve_uploads(filename):
    uploads_dir = get_abs_path("uploads")
    return send_from_directory(uploads_dir, filename)

@app.route("/api/editor/edit", methods=["POST"])
def edit_video():
    # 1. 获取请求参数
    data = request.get_json()
    video_ids = data.get("video_ids", [])
    voice_id = data.get("voice_id")
    bgm_id = data.get("bgm_id")
    speed = data.get("speed", 1.0)
    subtitle_path = (data.get("subtitle_path") or "").strip() or None

    # 2. 参数校验
    if not video_ids or not isinstance(video_ids, list) or len(video_ids) == 0:
        return jsonify({"code": 400, "msg": "视频ID列表不能为空"}), 400
    try:
        speed = float(speed)
    except Exception:
        return jsonify({"code": 400, "msg": "播放速度必须是数字"}), 400
    if speed < 0.5 or speed > 2.0:
        return jsonify({"code": 400, "msg": "播放速度超出范围（0.5~2.0）"}), 400

    # 3. 查询视频素材的绝对路径
    video_paths = []
    for vid in video_ids:
        mat = db_manager.get_material(vid)
        if not mat or mat["type"] != "video":
            return jsonify({"code": 400, "msg": f"视频素材ID {vid} 不存在或类型错误"}), 400
        # 转换为绝对路径
        abs_path = get_abs_path(mat["path"])
        if not os.path.exists(abs_path):
            return jsonify({"code": 400, "msg": f"视频文件不存在：{mat['path']}"}), 400
        video_paths.append(abs_path)

    # 4. 查询BGM素材的绝对路径（可选）
    voice_path = None
    if voice_id is not None:
        voice_mat = db_manager.get_material(voice_id)
        if not voice_mat or voice_mat["type"] != "audio":
            return jsonify({"code": 400, "msg": f"配音素材ID {voice_id} 不存在或类型错误"}), 400
        voice_path = get_abs_path(voice_mat["path"])
        if not os.path.exists(voice_path):
            return jsonify({"code": 400, "msg": f"配音文件不存在：{voice_mat['path']}"}), 400

    bgm_path = None
    if bgm_id is not None:
        bgm_mat = db_manager.get_material(bgm_id)
        if not bgm_mat or bgm_mat["type"] != "audio":
            return jsonify({"code": 400, "msg": f"BGM素材ID {bgm_id} 不存在或类型错误"}), 400
        bgm_path = get_abs_path(bgm_mat["path"])
        if not os.path.exists(bgm_path):
            return jsonify({"code": 400, "msg": f"BGM文件不存在：{bgm_mat['path']}"}), 400

    abs_sub_path = None
    if subtitle_path:
        abs_sub_path = get_abs_path(subtitle_path)
        if not os.path.isfile(abs_sub_path):
            return jsonify({"code": 400, "msg": f"字幕文件不存在：{subtitle_path}"}), 400

    # 5. 创建任务记录
    task_id = db_manager.add_task(video_ids, voice_id, bgm_id, speed)
    if not task_id:
        return jsonify({"code": 500, "msg": "创建剪辑任务失败"}), 500

    try:
        # 6. 调用剪辑逻辑
        db_manager.update_task(task_id, status="running")  # 更新任务状态为运行中
        output_path = video_editor.edit(video_paths, voice_path, bgm_path, speed, abs_sub_path)

        if output_path and os.path.exists(output_path):
            # 剪辑成功：更新任务状态和输出路径
            output_filename = os.path.basename(output_path)
            relative_output_path = os.path.relpath(output_path, get_abs_path(""))  # 存储相对路径
            preview_url = f"/uploads/{os.path.relpath(output_path, get_abs_path('uploads'))}"
            db_manager.update_task(
                task_id,
                status="success",
                output_path=relative_output_path,
                output_filename=output_filename,
                preview_url=preview_url,
                progress=100,
                error_message=None,
            )
            # 返回结果（包含预览URL和下载用的文件名）
            return jsonify({
                "code": 200,
                "msg": "剪辑成功",
                "data": {
                    "task_id": task_id,
                    "output_filename": output_filename,
                    "preview_url": preview_url
                }
            })
        else:
            # 剪辑失败
            db_manager.update_task(task_id, status="fail", progress=100, error_message="未生成输出文件")
            return jsonify({"code": 500, "msg": "剪辑失败，未生成输出文件"}), 500

    except Exception as e:
        db_manager.update_task(task_id, status="fail", progress=100, error_message=str(e))
        return jsonify({"code": 500, "msg": f"剪辑过程出错：{str(e)}"}), 500


@app.route("/api/editor/edit_async", methods=["POST"])
def edit_video_async():
    data = request.get_json() or {}
    video_ids = data.get("video_ids", [])
    voice_id = data.get("voice_id")
    bgm_id = data.get("bgm_id")
    speed = data.get("speed", 1.0)
    subtitle_path = (data.get("subtitle_path") or "").strip() or None

    if not video_ids or not isinstance(video_ids, list) or len(video_ids) == 0:
        return jsonify({"code": 400, "msg": "视频ID列表不能为空"}), 400
    try:
        speed = float(speed)
    except Exception:
        return jsonify({"code": 400, "msg": "播放速度必须是数字"}), 400
    if speed < 0.5 or speed > 2.0:
        return jsonify({"code": 400, "msg": "播放速度超出范围（0.5~2.0）"}), 400

    video_paths = []
    for vid in video_ids:
        mat = db_manager.get_material(vid)
        if not mat or mat["type"] != "video":
            return jsonify({"code": 400, "msg": f"视频素材ID {vid} 不存在或类型错误"}), 400
        abs_path = get_abs_path(mat["path"])
        if not os.path.exists(abs_path):
            return jsonify({"code": 400, "msg": f"视频文件不存在：{mat['path']}"}), 400
        video_paths.append(abs_path)

    bgm_path = None
    voice_path = None
    if voice_id is not None:
        voice_mat = db_manager.get_material(voice_id)
        if not voice_mat or voice_mat["type"] != "audio":
            return jsonify({"code": 400, "msg": f"配音素材ID {voice_id} 不存在或类型错误"}), 400
        voice_path = get_abs_path(voice_mat["path"])
        if not os.path.exists(voice_path):
            return jsonify({"code": 400, "msg": f"配音文件不存在：{voice_mat['path']}"}), 400

    if bgm_id is not None:
        bgm_mat = db_manager.get_material(bgm_id)
        if not bgm_mat or bgm_mat["type"] != "audio":
            return jsonify({"code": 400, "msg": f"BGM素材ID {bgm_id} 不存在或类型错误"}), 400
        bgm_path = get_abs_path(bgm_mat["path"])
        if not os.path.exists(bgm_path):
            return jsonify({"code": 400, "msg": f"BGM文件不存在：{bgm_mat['path']}"}), 400

    abs_sub_path = None
    if subtitle_path:
        abs_sub_path = get_abs_path(subtitle_path)
        if not os.path.isfile(abs_sub_path):
            return jsonify({"code": 400, "msg": f"字幕文件不存在：{subtitle_path}"}), 400

    task_id = db_manager.add_task(video_ids, voice_id, bgm_id, speed)
    if not task_id:
        return jsonify({"code": 500, "msg": "创建剪辑任务失败"}), 500

    db_manager.update_task(task_id, status="pending", progress=0, error_message=None)

    t = threading.Thread(target=_run_edit_task, args=(task_id, video_paths, voice_path, bgm_path, speed, abs_sub_path), daemon=True)
    with _TASK_LOCK:
        _TASK_THREADS[task_id] = t
    t.start()

    return jsonify({
        "code": 200,
        "msg": "任务已创建",
        "data": {"task_id": task_id}
    })

@app.route("/api/download/video/<filename>", methods=["GET"])
def download_video(filename):
    # 1. 校验文件是否存在
    output_path = os.path.join(OUTPUT_VIDEO_DIR, filename)
    if not os.path.exists(output_path):
        return jsonify({"code": 404, "msg": "视频文件不存在"}), 404

    # 2. 通过send_from_directory返回文件
    try:
        return send_from_directory(OUTPUT_VIDEO_DIR, filename, as_attachment=True)
    except Exception as e:
        return jsonify({"code": 500, "msg": f"下载失败：{str(e)}"}), 500


@app.route("/api/outputs", methods=["GET"])
def list_outputs():
    try:
        items = []

        # 优先：从任务表读取成功成品（产品级：可追溯）
        task_outputs = db_manager.get_success_outputs(limit=200)
        seen = set()
        for t in task_outputs:
            filename = t.get("output_filename")
            if not filename or filename in seen:
                continue
            abs_path = os.path.join(OUTPUT_VIDEO_DIR, filename)
            if not os.path.isfile(abs_path):
                continue
            stat = os.stat(abs_path)
            seen.add(filename)
            items.append({
                "filename": filename,
                "size": stat.st_size,
                "update_time": t.get("update_time") or datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                "preview_url": t.get("preview_url") or f"/uploads/videos/{filename}",
                "download_url": f"/api/download/video/{filename}",
                "task_id": t.get("id"),
            })

        # 兜底：扫目录补齐未入库成品
        if os.path.isdir(OUTPUT_VIDEO_DIR):
            for name in os.listdir(OUTPUT_VIDEO_DIR):
                if name in seen:
                    continue
                abs_path = os.path.join(OUTPUT_VIDEO_DIR, name)
                if not os.path.isfile(abs_path):
                    continue
                stat = os.stat(abs_path)
                items.append({
                    "filename": name,
                    "size": stat.st_size,
                    "update_time": datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "preview_url": f"/uploads/videos/{name}",
                    "download_url": f"/api/download/video/{name}",
                })

        items.sort(key=lambda x: x.get("_mtime", 0), reverse=True) if False else None
        # 用字符串时间排序在这里足够（格式为 YYYY-MM-DD HH:MM:SS），保持简单
        items.sort(key=lambda x: x.get("update_time") or "", reverse=True)
        return jsonify({"code": 200, "msg": "获取成品列表成功", "data": items})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"获取成品列表失败：{str(e)}"}), 500


@app.route("/api/output/delete", methods=["POST"])
def delete_output():
    data = request.get_json(silent=True) or {}
    filename = (data.get("filename") or "").strip()
    if not filename:
        return jsonify({"code": 400, "msg": "文件名不能为空"}), 400
    if os.path.basename(filename) != filename or ".." in filename or "/" in filename or "\\" in filename:
        return jsonify({"code": 400, "msg": "非法文件名"}), 400

    abs_path = os.path.normpath(os.path.join(OUTPUT_VIDEO_DIR, filename))
    try:
        if os.path.commonpath([os.path.normcase(abs_path), os.path.normcase(OUTPUT_VIDEO_DIR)]) != os.path.normcase(OUTPUT_VIDEO_DIR):
            return jsonify({"code": 400, "msg": "非法路径"}), 400
    except Exception:
        return jsonify({"code": 400, "msg": "非法路径"}), 400

    try:
        if not os.path.isfile(abs_path):
            return jsonify({"code": 404, "msg": "文件不存在"}), 404
        os.remove(abs_path)
        return jsonify({"code": 200, "msg": "删除成功"})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"删除失败：{str(e)}"}), 500


@app.route("/api/tasks", methods=["GET"])
def list_tasks():
    try:
        status = request.args.get("status")
        limit = int(request.args.get("limit", "50"))
        offset = int(request.args.get("offset", "0"))
        limit = max(1, min(limit, 200))
        offset = max(0, offset)
        tasks = db_manager.get_tasks(status=status, limit=limit, offset=offset)
        return jsonify({"code": 200, "msg": "获取任务列表成功", "data": tasks})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"获取任务列表失败：{str(e)}"}), 500


@app.route("/api/tasks/<int:task_id>", methods=["GET"])
def get_task(task_id: int):
    try:
        task = db_manager.get_task(task_id)
        if not task:
            return jsonify({"code": 404, "msg": "任务不存在"}), 404
        return jsonify({"code": 200, "msg": "获取任务成功", "data": task})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"获取任务失败：{str(e)}"}), 500


@app.route("/api/tasks/<int:task_id>/delete", methods=["POST"])
def delete_task(task_id: int):
    data = request.get_json(silent=True) or {}
    delete_output_file = data.get("delete_output", False) is True
    try:
        task = db_manager.get_task(task_id)
        if not task:
            return jsonify({"code": 404, "msg": "任务不存在"}), 404

        if delete_output_file:
            filename = task.get("output_filename")
            if filename:
                abs_path = os.path.normpath(os.path.join(OUTPUT_VIDEO_DIR, filename))
                try:
                    if os.path.isfile(abs_path):
                        os.remove(abs_path)
                except Exception as e:
                    return jsonify({"code": 500, "msg": f"删除成品文件失败：{e}"}), 500

        ok = db_manager.delete_task(task_id)
        if not ok:
            return jsonify({"code": 500, "msg": "删除任务失败"}), 500
        return jsonify({"code": 200, "msg": "删除任务成功"})
    except Exception as e:
        return jsonify({"code": 500, "msg": f"删除任务失败：{str(e)}"}), 500


# 删除素材接口
@app.route('/api/delete-material', methods=['POST'])
def delete_material():
    data = request.json
    file_path = data.get('file_path')
    logger.info(f"收到删除请求，原始file_path: {file_path}")
    file_path = unquote(file_path or "").strip()
    material_id = data.get('material_id')
    force = data.get("force") is True

    if not file_path:
        return jsonify({"status": "error", "message": "文件路径不能为空"}), 400

    # 兼容：既支持相对路径(uploads/...)也支持历史遗留的绝对路径，但最终必须落在素材目录下
    drive, _ = os.path.splitdrive(file_path)
    if drive or file_path.startswith(("\\", "/")):
        abs_file_path = os.path.normpath(file_path)
    else:
        safe_rel_path = file_path.lstrip("./")
        abs_file_path = os.path.normpath(os.path.join(BASE_DIR, safe_rel_path))
    logger.info(f"转换后的绝对路径: {abs_file_path}")

    valid_dirs = [
        os.path.normpath(MATERIAL_VIDEO_DIR),
        os.path.normpath(MATERIAL_AUDIO_DIR)
    ]

    try:
        abs_case = os.path.normcase(abs_file_path)
        valid_case = [os.path.normcase(d) for d in valid_dirs]
        if not any(os.path.commonpath([abs_case, d]) == d for d in valid_case):
            return jsonify({
                "status": "error",
                "message": f"非法文件路径（仅允许删除素材目录文件）：{abs_file_path}"
            }), 400
    except Exception:
        return jsonify({
            "status": "error",
            "message": f"非法文件路径（仅允许删除素材目录文件）：{abs_file_path}"
        }), 400

    try:
        if os.path.isfile(abs_file_path):
            if material_id is not None and not force:
                try:
                    refs = db_manager.get_task_ids_referencing_material(int(material_id), limit=20)
                except Exception:
                    refs = []
                if refs:
                    return jsonify({
                        "status": "error",
                        "message": f"该素材被任务引用，无法删除（任务ID示例：{','.join(map(str, refs[:10]))}）",
                        "code": 409,
                        "data": {"task_ids": refs},
                    }), 409

            os.remove(abs_file_path)
            if material_id is not None:
                try:
                    db_manager.delete_material(int(material_id))
                except Exception as e:
                    logger.warning(f"删除数据库记录失败: material_id={material_id}, err={e}")
            return jsonify({"status": "success", "message": "删除成功"})
        else:
            return jsonify({"status": "error", "message": "文件不存在"}), 404
    except Exception as e:
        return jsonify({"status": "error", "message": f"删除失败：{str(e)}"}), 500
# -------------------------- 程序入口 --------------------------
if __name__ == "__main__":
    app.run(host=FLASK_HOST, port=FLASK_PORT, debug=DEBUG)
