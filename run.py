# run.py
import sys
import os

# 把项目根目录加入Python路径（关键！）
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from api.app import app

if __name__ == "__main__":
    from config.settings import FLASK_HOST, FLASK_PORT, DEBUG
    app.run(host=FLASK_HOST, port=FLASK_PORT, debug=DEBUG)