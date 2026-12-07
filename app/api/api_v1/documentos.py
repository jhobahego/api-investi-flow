"""
Endpoints para extracción y gestión de contenido de documentos
"""
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, get_db
from app.models.user import User
from app.repositories.attachment_repository import AttachmentRepository
from app.schemas.document import (
    DocumentContentResponse,
    DocumentPagesResponse,
    DocumentPreviewResponse,
    DocumentUpdateContent,
)
from app.schemas.reindex import ReindexUploadResponse
from app.services.document_extraction_service import document_extraction_service
from app.services.document_generation_service import document_generation_service
from app.services.rag_service import rag_service

router = APIRouter(prefix="/documentos", tags=["documentos"])

attachment_repository = AttachmentRepository()


@router.get("/{attachment_id}/extract-content", response_model=DocumentContentResponse)
async def extract_document_content(
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Extrae el contenido de un documento .docx y lo convierte a HTML
    compatible con TipTap editor

    Args:
        attachment_id: ID del adjunto/documento
        db: Sesión de base de datos
        current_user: Usuario autenticado

    Returns:
        Dict con el contenido HTML y metadatos del documento

    Raises:
        HTTPException 404: Si el documento no existe
        HTTPException 403: Si el usuario no tiene permisos
        HTTPException 400: Si el formato no es .docx
        HTTPException 500: Si hay error en la extracción
    """
    # Obtener el adjunto
    attachment = attachment_repository.get(db, attachment_id)

    if not attachment:
        raise HTTPException(status_code=404, detail="Documento no encontrado")

    # Validar permisos (verificar que el usuario es dueño del proyecto padre)
    from app.services.attachment_service import attachment_service

    parent_type, parent_id = attachment_service._get_parent_info(attachment)

    try:
        attachment_service._validate_parent_entity(
            db, parent_type, parent_id, current_user.id
        )
    except HTTPException:
        raise HTTPException(
            status_code=403, detail="No tiene permisos para acceder a este documento"
        )

    # Validar tipo de archivo
    if attachment.file_type.lower() not in [
        "docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ]:
        raise HTTPException(
            status_code=400,
            detail="Solo se pueden extraer contenidos de archivos .docx",
        )

    # Extraer contenido
    html_content = document_extraction_service.extract_docx_to_html(
        str(attachment.file_path)
    )

    # Convertir attachment a dict y agregar html_content
    response_data: dict[str, Any] = {
        "id": attachment.id,
        "file_name": attachment.file_name,
        "file_type": attachment.file_type,
        "file_size": attachment.file_size,
        "file_path": attachment.file_path,
        "project_id": attachment.project_id,
        "phase_id": attachment.phase_id,
        "task_id": attachment.task_id,
        "created_at": attachment.created_at,
        "updated_at": attachment.updated_at,
        "html_content": html_content,  # Campo adicional
    }

    return DocumentContentResponse(**response_data)


@router.get("/{attachment_id}/preview", response_model=DocumentPreviewResponse)
async def get_document_preview(
    attachment_id: int,
    max_chars: int = 200,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Obtiene una vista previa en texto plano del documento

    Args:
        attachment_id: ID del adjunto/documento
        max_chars: Número máximo de caracteres (default: 200)
        db: Sesión de base de datos
        current_user: Usuario autenticado

    Returns:
        Dict con la vista previa del documento

    Raises:
        HTTPException 404: Si el documento no existe
        HTTPException 403: Si el usuario no tiene permisos
    """
    # Obtener el adjunto
    attachment = attachment_repository.get(db, attachment_id)

    if not attachment:
        raise HTTPException(status_code=404, detail="Documento no encontrado")

    # Validar permisos
    from app.services.attachment_service import attachment_service

    parent_type, parent_id = attachment_service._get_parent_info(attachment)

    try:
        attachment_service._validate_parent_entity(
            db, parent_type, parent_id, current_user.id
        )
    except HTTPException:
        raise HTTPException(
            status_code=403, detail="No tiene permisos para acceder a este documento"
        )

    # Obtener vista previa
    preview = document_extraction_service.get_document_preview(
        str(attachment.file_path), max_chars=max_chars
    )

    return DocumentPreviewResponse(
        attachment_id=attachment_id,
        file_name=attachment.file_name,
        preview=preview,
        max_chars=max_chars,
    )


@router.get("/{attachment_id}/extract-pages", response_model=DocumentPagesResponse)
async def extract_document_pages(
    attachment_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Extrae el contenido de un documento .docx dividido en páginas HTML

    Args:
        attachment_id: ID del adjunto/documento
        db: Sesión de base de datos
        current_user: Usuario autenticado

    Returns:
        Dict con las páginas HTML y metadatos del documento

    Raises:
        HTTPException 404: Si el documento no existe
        HTTPException 403: Si el usuario no tiene permisos
        HTTPException 400: Si el formato no es .docx
        HTTPException 500: Si hay error en la extracción
    """
    # Obtener el adjunto
    attachment = attachment_repository.get(db, attachment_id)

    if not attachment:
        raise HTTPException(status_code=404, detail="Documento no encontrado")

    # Validar permisos
    from app.services.attachment_service import attachment_service

    parent_type, parent_id = attachment_service._get_parent_info(attachment)

    try:
        attachment_service._validate_parent_entity(
            db, parent_type, parent_id, current_user.id
        )
    except HTTPException:
        raise HTTPException(
            status_code=403, detail="No tiene permisos para acceder a este documento"
        )

    # Validar tipo de archivo
    if attachment.file_type.lower() not in [
        "docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ]:
        raise HTTPException(
            status_code=400,
            detail="Solo se pueden extraer contenidos de archivos .docx",
        )

    # Extraer contenido en páginas
    pages = document_extraction_service.extract_docx_to_pages(str(attachment.file_path))

    # Convertir attachment a dict y agregar páginas
    response_data: dict[str, Any] = {
        "id": attachment.id,
        "file_name": attachment.file_name,
        "file_type": attachment.file_type,
        "file_size": attachment.file_size,
        "file_path": attachment.file_path,
        "project_id": attachment.project_id,
        "phase_id": attachment.phase_id,
        "task_id": attachment.task_id,
        "created_at": attachment.created_at,
        "updated_at": attachment.updated_at,
        "pages": pages,
        "total_pages": len(pages),
    }

    return DocumentPagesResponse(**response_data)


@router.put("/{attachment_id}/content")
async def update_document_content(
    attachment_id: int,
    content_in: DocumentUpdateContent,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Actualiza el contenido de un documento .docx a partir de las páginas HTML editadas.

    Args:
        attachment_id: ID del adjunto/documento
        content_in: Contenido del documento (páginas HTML)
        db: Sesión de base de datos
        current_user: Usuario autenticado

    Returns:
        Dict con mensaje de éxito

    Raises:
        HTTPException 404: Si el documento no existe
        HTTPException 403: Si el usuario no tiene permisos
        HTTPException 400: Si el formato no es .docx
        HTTPException 500: Si hay error en la generación
    """
    # Obtener el adjunto
    attachment = attachment_repository.get(db, attachment_id)

    if not attachment:
        raise HTTPException(status_code=404, detail="Documento no encontrado")

    # Validar permisos
    from app.services.attachment_service import attachment_service

    parent_type, parent_id = attachment_service._get_parent_info(attachment)

    try:
        attachment_service._validate_parent_entity(
            db, parent_type, parent_id, current_user.id
        )
    except HTTPException:
        raise HTTPException(
            status_code=403, detail="No tiene permisos para modificar este documento"
        )

    # Validar tipo de archivo
    if attachment.file_type.lower() not in [
        "docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ]:
        raise HTTPException(
            status_code=400,
            detail="Solo se puede actualizar el contenido de archivos .docx",
        )

    # Convertir HTML a DOCX
    file_path = str(attachment.file_path)
    document_generation_service.html_pages_to_docx(content_in.pages, file_path)

    # Actualizar tamaño en BD y fecha de actualización
    import os

    if os.path.exists(file_path):
        attachment.file_size = os.path.getsize(file_path)

    db.commit()

    rag_service.enqueue_attachment_text_indexing(attachment)

    return {"message": "Documento actualizado exitosamente"}


@router.get("/{attachment_id}/search")
async def search_document_content(
    attachment_id: int,
    q: str,
    top_k: int = Query(default=5, ge=1, le=20),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Búsqueda semántica sobre los fragmentos indexados de un documento.

    La validación de pertenencia al proyecto se realiza dentro del servicio RAG,
    por lo que un usuario sin acceso recibe 403 y un documento inexistente 404.
    """
    results = rag_service.retrieve_for_attachment(
        db,
        attachment_id=attachment_id,
        user_id=current_user.id,  # type: ignore
        query=q,
        top_k=top_k,
    )
    return {"attachment_id": attachment_id, "query": q, "results": results}


@router.post(
    "/{attachment_id}/reindex",
    status_code=status.HTTP_202_ACCEPTED,
)
async def reindex_document(
    attachment_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Reencola el indexado RAG de un documento.

    La autorización y el cambio a `pending` ocurren dentro de la petición; la
    extracción y el encolado corren en un background task con su propia sesión,
    por lo que la respuesta no espera a la lectura del archivo.

    Raises:
        HTTPException 404: Si el documento o su proyecto no existen
        HTTPException 403: Si el usuario no es propietario del proyecto
    """
    rag_service.authorize_attachment_reindex(
        db,
        attachment_id=attachment_id,
        user_id=current_user.id,
    )
    background_tasks.add_task(rag_service.run_reindex, [attachment_id])
    return {"attachment_id": attachment_id, "status": "queued"}


@router.post(
    "/{attachment_id}/reindex/upload",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ReindexUploadResponse,
)
async def reindex_document_with_upload(
    attachment_id: int,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ReindexUploadResponse:
    """
    Restaura el archivo físico de un documento y reencola su indexado RAG.

    Es una vía de recuperación manual para adjuntos cuyo archivo se perdió del
    disco: el dueño vuelve a subir el documento original, se guarda en la ruta
    ya registrada y el indexado se agenda igual que en `reindex`.

    Raises:
        HTTPException 404: Si el documento o su proyecto no existen
        HTTPException 403: Si el usuario no es propietario del proyecto
        HTTPException 400: Si el archivo no tiene un tipo o tamaño permitido
        HTTPException 500: Si falla el guardado o la actualización del registro
    """
    from app.services.attachment_service import attachment_service

    # Trabajo síncrono fuera del event loop; la sesión DB se usa un hilo a la vez
    attachment = await run_in_threadpool(
        rag_service.authorize_attachment_reindex,
        db,
        attachment_id=attachment_id,
        user_id=current_user.id,
        mark_pending=False,
    )
    await run_in_threadpool(
        attachment_service.replace_attachment_file, db, attachment, file
    )
    background_tasks.add_task(rag_service.run_reindex, [attachment_id])
    return ReindexUploadResponse(attachment_id=attachment_id, status="queued")
