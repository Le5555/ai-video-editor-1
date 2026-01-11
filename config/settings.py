# config/settings.py
import os

# 项目根目录（自动计算，无需手动改）
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 服务配置
FLASK_HOST = "0.0.0.0"
FLASK_PORT = 5000
DEBUG = True

# 存储路径配置
UPLOAD_ROOT = os.path.join(BASE_DIR, "uploads")
# 素材路径
MATERIAL_VIDEO_DIR = os.path.join(UPLOAD_ROOT, "materials", "videos")
MATERIAL_AUDIO_DIR = os.path.join(UPLOAD_ROOT, "materials", "audios")
# 成品视频路径
OUTPUT_VIDEO_DIR = os.path.join(UPLOAD_ROOT, "videos")

# 允许的文件扩展名（小写）
ALLOWED_VIDEO_EXT = (".mp4", ".avi", ".mov")
ALLOWED_AUDIO_EXT = (".mp3", ".wav", ".flac")

# 自动创建目录（避免手动建）
for dir_path in [UPLOAD_ROOT, MATERIAL_VIDEO_DIR, MATERIAL_AUDIO_DIR, OUTPUT_VIDEO_DIR]:
    if not os.path.exists(dir_path):
        os.makedirs(dir_path)

# =========================
# AI (DeepSeek/OpenAI-compatible)
# =========================
# 通过环境变量注入密钥，避免写入代码库
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "sk-84f80df638414e4e89f60a3507d356f1")
DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

# =========================
# TTS (Baidu Intelligent Cloud)
# =========================
BAIDU_APP_ID = os.environ.get("BAIDU_APP_ID", "7396532")
BAIDU_API_KEY = os.environ.get("BAIDU_API_KEY", "TTI6soTvhgaKdXATP7SYZWVp")
BAIDU_SECRET_KEY = os.environ.get("BAIDU_SECRET_KEY", "JksQ0PA545ChX9uzdtGPhPSVpvkvQu3I")
# 客户端唯一标识：可用机器名/UUID，留空则后端自动生成
BAIDU_CUID = os.environ.get("BAIDU_CUID", "")
