import config
from data import seed


def restore_sources(db_path=None):
    """重建源表，返回各表行数。"""
    db_path = db_path or config.DB_PATH
    counts = seed.build(db_path=db_path)
    return {"restored": True, "db_path": db_path, "counts": counts}