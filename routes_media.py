from fastapi import APIRouter, HTTPException, status, Depends, UploadFile, File, Form, Query
from typing import Optional, List
from models import MediaResponse, MediaUpdate, MediaListResponse
from auth import get_current_user_id
from database import cosmos_db
from storage import blob_storage
from utils import validate_file_type, validate_file_size, generate_thumbnail
from datetime import datetime
import uuid
import json
import logging

log_handler = logging.getLogger(__name__)

media_router = APIRouter(prefix="/media", tags=["Media Management"])


@media_router.post("", response_model=MediaResponse, status_code=status.HTTP_201_CREATED)
async def upload_media_file(
    file: UploadFile = File(...),
    description: Optional[str] = Form(None),
    tags: Optional[str] = Form(None),
    user_id: str = Depends(get_current_user_id),
):
    """
    Upload a new image or video file
    """
    try:
        file_type = validate_file_type(file)
        content_size = validate_file_size(file)

        tag_array = None
        tags_provided = tags is not None

        if tags_provided:
            try:
                tag_array = json.loads(tags)
                is_valid_array = isinstance(tag_array, list)
                if not is_valid_array:
                    raise ValueError("Tags must be an array")
            except json.JSONDecodeError:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid tags format. Must be a JSON array.",
                )

        file_data = await file.read()
        await file.seek(0)

        storage_name, storage_url = blob_storage.upload_file(
            file.file, user_id, file.filename, file.content_type
        )

        preview_url = None
        is_image_type = file_type == "image"

        if is_image_type:
            preview_data = generate_thumbnail(file_data)
            preview_generated = preview_data is not None

            if preview_generated:
                try:
                    import io
                    preview_stream = io.BytesIO(preview_data)
                    preview_name, preview_url = blob_storage.upload_file(
                        preview_stream,
                        user_id,
                        f"thumb_{file.filename}",
                        "image/jpeg",
                    )
                except Exception as thumb_err:
                    log_handler.warning(f"Failed to upload thumbnail: {thumb_err}")

        unique_id = str(uuid.uuid4())
        timestamp = datetime.utcnow().isoformat()

        media_record = {
            "id": unique_id,
            "userId": user_id,
            "fileName": storage_name,
            "originalFileName": file.filename,
            "mediaType": file_type,
            "fileSize": content_size,
            "mimeType": file.content_type,
            "blobUrl": storage_url,
            "thumbnailUrl": preview_url,
            "description": description,
            "tags": tag_array,
            "uploadedAt": timestamp,
            "updatedAt": timestamp,
        }

        saved_record = cosmos_db.create_media(media_record)

        return MediaResponse(**saved_record)

    except HTTPException:
        raise
    except Exception as unexpected_err:
        log_handler.error(f"Upload error: {unexpected_err}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to upload media: {str(unexpected_err)}",
        )


@media_router.get("/search", response_model=MediaListResponse, status_code=status.HTTP_200_OK)
async def find_media_by_query(
    query: str = Query(..., min_length=1),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    user_id: str = Depends(get_current_user_id),
):
    """
    Search media files by filename, description, or tags
    """
    try:
        result_items, result_count = cosmos_db.search_media(
            user_id=user_id, query=query, page=page, page_size=pageSize
        )

        response_items = [MediaResponse(**item) for item in result_items]

        return MediaListResponse(
            items=response_items, total=result_count, page=page, pageSize=pageSize
        )

    except Exception as search_err:
        log_handler.error(f"Search media error: {search_err}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to search media",
        )


@media_router.get("", response_model=MediaListResponse, status_code=status.HTTP_200_OK)
async def fetch_user_media_list(
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    mediaType: Optional[str] = Query(None, regex="^(image|video)$"),
    user_id: str = Depends(get_current_user_id),
):
    """
    Retrieve paginated list of user's media files
    """
    try:
        found_items, item_count = cosmos_db.get_user_media(
            user_id=user_id, page=page, page_size=pageSize, media_type=mediaType
        )

        response_list = [MediaResponse(**item) for item in found_items]

        return MediaListResponse(
            items=response_list, total=item_count, page=page, pageSize=pageSize
        )

    except Exception as fetch_err:
        log_handler.error(f"Get media list error: {fetch_err}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve media list",
        )


@media_router.get("/{media_id}", response_model=MediaResponse, status_code=status.HTTP_200_OK)
async def fetch_media_details(
    media_id: str,
    user_id: str = Depends(get_current_user_id),
):
    """
    Retrieve details of a specific media file
    """
    try:
        media_record = cosmos_db.get_media_by_id(media_id, user_id)
        record_not_found = media_record is None

        if record_not_found:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Media not found"
            )

        record_owner = media_record["userId"]
        is_owner = record_owner == user_id

        if not is_owner:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to access this media",
            )

        return MediaResponse(**media_record)

    except HTTPException:
        raise
    except Exception as retrieval_err:
        log_handler.error(f"Get media error: {retrieval_err}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve media",
        )


@media_router.put("/{media_id}", response_model=MediaResponse, status_code=status.HTTP_200_OK)
async def modify_media_metadata(
    media_id: str,
    update_data: MediaUpdate,
    user_id: str = Depends(get_current_user_id),
):
    """
    Update description and tags of a media file
    """
    try:
        existing_media = cosmos_db.get_media_by_id(media_id, user_id)
        media_not_found = existing_media is None

        if media_not_found:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Media not found"
            )

        media_owner = existing_media["userId"]
        user_is_owner = media_owner == user_id

        if not user_is_owner:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to update this media",
            )

        modification_time = datetime.utcnow().isoformat()
        update_fields = {"updatedAt": modification_time}

        description_provided = update_data.description is not None
        if description_provided:
            update_fields["description"] = update_data.description

        tags_provided = update_data.tags is not None
        if tags_provided:
            update_fields["tags"] = update_data.tags

        modified_media = cosmos_db.update_media(media_id, user_id, update_fields)

        return MediaResponse(**modified_media)

    except HTTPException:
        raise
    except ValueError as val_err:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(val_err)
        )
    except Exception as update_err:
        log_handler.error(f"Update media error: {update_err}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to update media",
        )


@media_router.delete("/{media_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_media_file(
    media_id: str,
    user_id: str = Depends(get_current_user_id),
):
    """
    Delete a media file and its metadata
    """
    try:
        target_media = cosmos_db.get_media_by_id(media_id, user_id)
        resource_not_found = target_media is None

        if resource_not_found:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Media not found"
            )

        resource_owner = target_media["userId"]
        is_authorized = resource_owner == user_id

        if not is_authorized:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to delete this media",
            )

        blob_storage.delete_file(target_media["fileName"])

        has_thumbnail = target_media.get("thumbnailUrl") is not None
        if has_thumbnail:
            try:
                original_name = target_media['originalFileName'].split('/')[-1]
                thumb_blob_name = target_media["fileName"].replace(
                    original_name,
                    f"thumb_{original_name}",
                )
                blob_storage.delete_file(thumb_blob_name)
            except Exception as thumb_del_err:
                log_handler.warning(f"Failed to delete thumbnail: {thumb_del_err}")

        cosmos_db.delete_media(media_id, user_id)

        return None

    except HTTPException:
        raise
    except Exception as deletion_err:
        log_handler.error(f"Delete media error: {deletion_err}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete media",
        )
