import sys
import os
import sqlite3

# 获取项目根目录（db目录的父目录）
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 将项目根目录加入Python路径
sys.path.append(PROJECT_ROOT)

# 数据库文件路径
DB_PATH = os.path.join(PROJECT_ROOT, "video_editor.db")

class DBManager:
    def __init__(self):
        self.db_path = DB_PATH  # 统一数据库路径
        # 初始化表
        self._init_tables()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
        except Exception:
            pass
        return conn

    @staticmethod
    def _table_columns(cursor, table_name: str) -> set:
        cursor.execute(f"PRAGMA table_info({table_name})")
        return {row[1] for row in cursor.fetchall()}

    def _ensure_columns(self, cursor, table_name: str, columns: dict):
        existing = self._table_columns(cursor, table_name)
        for name, col_def in columns.items():
            if name in existing:
                continue
            cursor.execute(f"ALTER TABLE {table_name} ADD COLUMN {name} {col_def}")

    def _init_tables(self):
        """初始化表结构（素材表+任务表），并在已有数据库上做增量迁移与索引补齐"""
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            # 素材表：补齐产品级元数据（duration/width/height/size）
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS materials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                path TEXT NOT NULL UNIQUE,
                type TEXT NOT NULL,
                duration REAL,
                width INTEGER,
                height INTEGER,
                size INTEGER,
                create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)
            # 任务表：补齐输出与错误信息字段（用于历史记录/成品库从DB读取）
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                video_ids TEXT NOT NULL,
                voice_id INTEGER,
                bgm_id INTEGER,
                speed FLOAT DEFAULT 1.0,
                output_path TEXT,
                output_filename TEXT,
                preview_url TEXT,
                status TEXT DEFAULT 'pending',
                progress INTEGER DEFAULT 0,
                error_message TEXT,
                create_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                update_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)

            # 迁移：为旧库补列（SQLite不支持 ADD COLUMN IF NOT EXISTS）
            self._ensure_columns(cursor, "materials", {
                "duration": "REAL",
                "width": "INTEGER",
                "height": "INTEGER",
                "size": "INTEGER",
            })
            self._ensure_columns(cursor, "tasks", {
                "voice_id": "INTEGER",
                "output_filename": "TEXT",
                "preview_url": "TEXT",
                "progress": "INTEGER DEFAULT 0",
                "error_message": "TEXT",
            })

            # 索引：列表/筛选/状态查询
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_materials_type_time ON materials(type, create_time)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status_time ON tasks(status, create_time)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_tasks_update_time ON tasks(update_time)")

            # 回填：旧任务记录缺少 output_filename/preview_url/progress
            try:
                cursor.execute(
                    """
                    SELECT id, output_path, status, output_filename, preview_url, progress
                    FROM tasks
                    WHERE output_path IS NOT NULL AND output_path <> ''
                    """
                )
                for row in cursor.fetchall():
                    task_id = row["id"]
                    output_path = row["output_path"] or ""
                    status = row["status"] or ""
                    output_filename = row["output_filename"]
                    preview_url = row["preview_url"]
                    progress = row["progress"] or 0

                    updates = {}
                    if not output_filename:
                        # output_path 可能是相对路径（含反斜杠），取 basename 即可
                        base = os.path.basename(str(output_path).replace("\\", "/"))
                        if base:
                            updates["output_filename"] = base
                    if not preview_url:
                        filename = updates.get("output_filename") or output_filename
                        if filename:
                            updates["preview_url"] = f"/uploads/videos/{filename}"
                    if progress == 0 and status in ("success", "fail"):
                        updates["progress"] = 100

                    if updates:
                        set_parts = [f"{k}=?" for k in updates.keys()]
                        params = list(updates.values()) + [task_id]
                        cursor.execute(f"UPDATE tasks SET {', '.join(set_parts)} WHERE id=?", params)
            except Exception:
                pass

            conn.commit()
            print("表初始化成功！")
        except Exception as e:
            print(f"初始化表失败：{e}")
            if conn:
                conn.rollback()
        finally:
            # 关闭游标和连接，释放资源
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def add_material(self, name, path, file_type, duration=None, width=None, height=None, size=None):
        """新增素材
        :param name: 文件名
        :param path: 存储路径（相对路径）
        :param file_type: video/audio
        :param duration: 时长（秒）
        :param width: 宽（视频）
        :param height: 高（视频）
        :param size: 文件大小（bytes）
        :return: 素材ID（失败返回None）
        """
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO materials (name, path, type, duration, width, height, size) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name, path, file_type, duration, width, height, size)
            )
            conn.commit()
            return cursor.lastrowid
        except Exception as e:
            print(f"新增素材失败：{e}")
            if conn:
                conn.rollback()
            return None
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def get_material(self, material_id):
        """查询单个素材
        :param material_id: 素材ID
        :return: 素材字典（None=不存在）
        """
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM materials WHERE id=?", (material_id,))
            row = cursor.fetchone()
            if row:
                return dict(row)
            return None
        except Exception as e:
            print(f"查询素材失败：{e}")
            return None
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def add_task(self, video_ids, voice_id, bgm_id, speed):
        """新增剪辑任务
        :param video_ids: 视频ID列表，如[1,2]
        :param voice_id: 配音音频ID（None=无）
        :param bgm_id: 音频ID（None=无）
        :param speed: 播放速度
        :return: 任务ID
        """
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            video_ids_str = ",".join(map(str, video_ids))
            cursor.execute(
                "INSERT INTO tasks (video_ids, voice_id, bgm_id, speed) VALUES (?, ?, ?, ?)",
                (video_ids_str, voice_id, bgm_id, speed)
            )
            conn.commit()
            return cursor.lastrowid
        except Exception as e:
            print(f"新增任务失败：{e}")
            if conn:
                conn.rollback()
            return None
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def update_task(self, task_id, **kwargs):
        """更新任务（比如状态、成品路径）
        :param task_id: 任务ID
        :param kwargs: 要更新的字段，如status='success', output_path='xxx'
        """
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            # 拼接更新语句
            update_fields = []
            params = []
            for k, v in kwargs.items():
                update_fields.append(f"{k}=?")
                params.append(v)
            params.append(task_id)
            # 加更新时间
            update_fields.append("update_time=CURRENT_TIMESTAMP")
            sql = f"UPDATE tasks SET {','.join(update_fields)} WHERE id=?"
            cursor.execute(sql, params)
            conn.commit()
            return True
        except Exception as e:
            print(f"更新任务失败：{e}")
            if conn:
                conn.rollback()
            return False
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def delete_material(self, material_id):
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute("DELETE FROM materials WHERE id = ?", (material_id,))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            print(f"数据库删除失败: {e}")
            if conn:
                conn.rollback()
            return False
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def get_all_materials(self):
        """查询所有素材，按上传时间倒序排列"""
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            # 查询所有素材，并按上传时间倒序排列（最新上传的在前面）
            cursor.execute("""
                SELECT id, name, path, type, duration, width, height, size, create_time
                FROM materials 
                ORDER BY create_time DESC
            """)
            return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"查询所有素材失败：{e}")
            return []
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def clear_materials(self):
        """清空所有素材记录（不处理磁盘文件）"""
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute("DELETE FROM materials")
            conn.commit()
            return cursor.rowcount
        except Exception as e:
            print(f"清空素材失败：{e}")
            if conn:
                conn.rollback()
            raise
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def get_task(self, task_id: int):
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM tasks WHERE id=?", (task_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        except Exception as e:
            print(f"查询任务失败：{e}")
            return None
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def get_tasks(self, status: str = None, limit: int = 50, offset: int = 0):
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            sql = "SELECT * FROM tasks"
            params = []
            if status:
                sql += " WHERE status=?"
                params.append(status)
            sql += " ORDER BY create_time DESC LIMIT ? OFFSET ?"
            params.extend([limit, offset])
            cursor.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"查询任务列表失败：{e}")
            return []
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def delete_task(self, task_id: int):
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            print(f"删除任务失败：{e}")
            if conn:
                conn.rollback()
            return False
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def get_success_outputs(self, limit: int = 200):
        """从任务表读取成功的成品信息（用于成品库）；limit 防止返回过大"""
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, output_filename, output_path, preview_url, update_time
                FROM tasks
                WHERE status='success' AND output_filename IS NOT NULL AND output_filename <> ''
                ORDER BY update_time DESC
                LIMIT ?
                """,
                (limit,)
            )
            return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"查询成品失败：{e}")
            return []
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

    def get_task_ids_referencing_material(self, material_id: int, limit: int = 50):
        """返回引用该素材的任务ID列表（video_ids 以逗号分隔存储）"""
        conn = None
        cursor = None
        try:
            conn = self._connect()
            cursor = conn.cursor()
            mid = str(int(material_id))
            like_1 = mid
            like_2 = f"{mid},%"
            like_3 = f"%,{mid},%"
            like_4 = f"%,{mid}"
            cursor.execute(
                """
                SELECT id FROM tasks
                WHERE bgm_id=?
                   OR video_ids=?
                   OR video_ids LIKE ?
                   OR video_ids LIKE ?
                   OR video_ids LIKE ?
                ORDER BY create_time DESC
                LIMIT ?
                """,
                (material_id, like_1, like_2, like_3, like_4, limit)
            )
            return [row["id"] for row in cursor.fetchall()]
        except Exception as e:
            print(f"查询素材引用失败：{e}")
            return []
        finally:
            if cursor:
                cursor.close()
            if conn:
                conn.close()

# 单例（全局唯一）
db_manager = DBManager()

# 测试代码（运行此文件可测试）
if __name__ == "__main__":
    # 测试新增素材
    mat_id = db_manager.add_material("test.mp4", "uploads/materials/videos/test.mp4", "video")
    print(f"新增素材ID：{mat_id}")
    # 测试查询素材
    mat = db_manager.get_material(mat_id)
    print(f"查询素材：{mat}")
    # 测试新增任务
    task_id = db_manager.add_task([1], mat_id, 1.0)
    print(f"新增任务ID：{task_id}")
    # 测试更新任务
    db_manager.update_task(task_id, status="success", output_path="uploads/videos/test_out.mp4")
    # 测试查询所有素材
    all_mats = db_manager.get_all_materials()
    print(f"所有素材：{all_mats}")
