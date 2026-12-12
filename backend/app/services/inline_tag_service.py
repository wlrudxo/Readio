from ..utils.files import read_json
from .project_service import get_project_dir


def read_inline_tags(book_id: str) -> dict:
    return read_json(get_project_dir(book_id) / "segments" / "v5_inline_tags.json", default={})
