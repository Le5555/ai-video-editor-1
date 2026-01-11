# utils/file.py
import os
import uuid
from config.settings import BASE_DIR, ALLOWED_VIDEO_EXT, ALLOWED_AUDIO_EXT



#def get_unique_filename(filename):
 #   """生成唯一文件名（避免重复）"""
  #  ext = os.path.splitext(filename)[-1].lower()
   # unique_name = str(uuid.uuid4()) + ext
    #return unique_name

def get_original_filename(original_name):
    # 可选：去除文件名中的特殊字符，避免路径错误（推荐保留）
    invalid_chars = ['\\', '/', ':', '*', '?', '"', '<', '>', '|']
    for char in invalid_chars:
        original_name = original_name.replace(char, '_')
    return original_name

def allowed_file(filename, file_type="video"):
    """校验文件扩展名是否允许"""
    ext = os.path.splitext(filename)[-1].lower()
    if file_type == "video":
        return ext in ALLOWED_VIDEO_EXT
    elif file_type == "audio":
        return ext in ALLOWED_AUDIO_EXT
    return False

def safe_remove(file_path):
    try:
        if os.path.exists(file_path):
            os.remove(file_path)
    except Exception as e:
        print(f"删除文件失败：{e}")

def get_abs_path(rel_path):
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_dir, rel_path)