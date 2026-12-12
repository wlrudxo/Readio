from pydantic import BaseModel
from fastapi import APIRouter

from ..services import library_folder_service as folders
from ..services.library_folder_service import Section

router = APIRouter(prefix="/library", tags=["library-folders"])


class CreateFolderRequest(BaseModel):
    name: str
    book_ids: list[str] = []
    replace_entry: str | None = None


class RenameFolderRequest(BaseModel):
    name: str


class MoveBooksRequest(BaseModel):
    book_ids: list[str]
    folder_id: str | None = None


class OrderRequest(BaseModel):
    order: list[str]


class FolderBooksRequest(BaseModel):
    book_ids: list[str]


@router.get("/folders")
def get_layouts() -> dict:
    return {"sections": folders.get_layouts()}


@router.post("/{section}/folders")
def create_folder(section: Section, payload: CreateFolderRequest) -> dict:
    return folders.create_folder(section, payload.name, payload.book_ids, replace_entry=payload.replace_entry)


@router.put("/{section}/folders/order")
def set_order(section: Section, payload: OrderRequest) -> dict:
    return folders.set_order(section, payload.order)


@router.post("/{section}/folders/move")
def move_books(section: Section, payload: MoveBooksRequest) -> dict:
    return folders.move_books(section, payload.book_ids, payload.folder_id)


@router.patch("/{section}/folders/{folder_id}")
def rename_folder(section: Section, folder_id: str, payload: RenameFolderRequest) -> dict:
    return folders.rename_folder(section, folder_id, payload.name)


@router.put("/{section}/folders/{folder_id}/books")
def set_folder_books(section: Section, folder_id: str, payload: FolderBooksRequest) -> dict:
    return folders.set_folder_books(section, folder_id, payload.book_ids)


@router.delete("/{section}/folders/{folder_id}")
def delete_folder(section: Section, folder_id: str) -> dict:
    return folders.delete_folder(section, folder_id)
