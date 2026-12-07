import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from urllib.parse import quote

logger = logging.getLogger(__name__)

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.database import get_db
from app.models.project import Project
from app.models.user import User
from app.schemas.attachment import AttachmentResponse
from app.schemas.project import (
    ProjectCreate,
    ProjectListResponse,
    ProjectResponse,
    ProjectUpdate,
    ProjectWithPhasesResponse,
)
from app.services.attachment_service import attachment_service
from app.services.project_service import project_service
from app.services.rag_service import rag_service

router = APIRouter()


@router.post("/", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    *,
    db: Session = Depends(get_db),
    project_in: ProjectCreate,
    current_user: User = Depends(get_current_user),
) -> ProjectResponse:
    """
    Crear un nuevo proyecto.

    - **name**: Nombre del proyecto (requerido)
    - **description**: Descripción del proyecto (opcional)
    - **research_type**: Tipo de investigación (opcional)
    - **institution**: Institución (opcional)
    - **research_group**: Grupo de investigación (opcional)
    - **category**: Categoría del proyecto (opcional)
    - **status**: Estado del proyecto (opcional, por defecto: planning)
    """
    try:
        project = project_service.create_project(
            db=db,
            project_in=project_in,
            owner_id=current_user.id,  # type: ignore
        )
        return project
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {str(e)}",
        )


@router.post("/{project_id}/documentos", status_code=status.HTTP_201_CREATED)
async def upload_document(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
) -> AttachmentResponse:
    """
    Subir un nuevo documento al proyecto.

    Solo el propietario del proyecto puede subir documentos.
    """
    try:
        document = attachment_service.create_attachment(
            db=db,
            file=file,
            parent_type="project",
            parent_id=project_id,
            user_id=current_user.id,  # type: ignore
        )

        return AttachmentResponse.model_validate(document)

    except Exception:
        raise


@router.put("/{project_id}/documentos", response_model=AttachmentResponse)
async def replace_document(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
) -> AttachmentResponse:
    """
    Reemplazar el documento adjunto del proyecto.

    Solo el propietario del proyecto puede reemplazar el documento.
    """
    try:
        document = attachment_service.replace_attachment(
            db=db,
            file=file,
            parent_type="project",
            parent_id=project_id,
            user_id=current_user.id,  # type: ignore
        )

        return AttachmentResponse.model_validate(document)

    except Exception:
        raise


@router.get("/", response_model=List[ProjectListResponse])
def list_projects(
    *,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[Project]:
    """
    Listar todos los proyectos del usuario autenticado.

    Retorna una lista con todos los proyectos creados por el usuario actual,
    ordenados por fecha de creación (más recientes primero).
    """
    try:
        projects = project_service.get_user_projects(db=db, owner_id=current_user.id)  # type: ignore
        return projects
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {str(e)}",
        )


@router.get("/search", response_model=List[ProjectListResponse])
async def list_user_projects_by_search(
    *,
    db: Session = Depends(get_db),
    query: Optional[str] = None,
    current_user: User = Depends(get_current_user),
) -> List[Project]:
    """
    Listar todos los proyectos del usuario autenticado que coincidan con la búsqueda.

    Retorna una lista con todos los proyectos creados por el usuario actual,
    cuyo nombre contenga la subcadena de búsqueda, ordenados por fecha de creación (más recientes primero).
    Si no se proporciona una cadena de búsqueda, se retornan todos los proyectos del usuario.
    """
    return project_service.search_user_projects_by_name(
        db=db,
        query=query,  # type: ignore
        owner_id=current_user.id,  # type: ignore
    )


def _raise_if_project_archived(
    *,
    db: Session,
    project_id: int,
    owner_id: int,
) -> None:
    """Lanzar 404 si el proyecto del owner está archivado.

    Solo intercepta el caso archivado+propio para no alterar el
    comportamiento existente (403/404) del resto de casos.
    """
    archived = project_service.find_archived_user_project(
        db=db, project_id=project_id, owner_id=owner_id
    )
    if archived is not None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Proyecto no encontrado o no tienes permisos para acceder a él",
        )


@router.get("/archived", response_model=List[ProjectListResponse])
def list_archived_projects(
    *,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> List[Project]:
    """
    Listar solo los proyectos archivados del usuario autenticado.
    """
    try:
        projects = project_service.get_archived_user_projects(
            db=db, owner_id=current_user.id  # type: ignore
        )
        return projects
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {str(e)}",
        )


@router.post("/{project_id}/restore", response_model=ProjectResponse)
def restore_project(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    current_user: User = Depends(get_current_user),
) -> ProjectResponse:
    """
    Restaurar un proyecto archivado.

    Solo el propietario puede restaurarlo. Retorna 404 si no existe
    o no pertenece al usuario, 400 si no estaba archivado.
    """
    try:
        project = project_service.restore_user_project(
            db=db,
            project_id=project_id,
            owner_id=current_user.id,  # type: ignore
        )
        return project
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {str(e)}",
        )


@router.delete("/{project_id}/permanent", status_code=status.HTTP_204_NO_CONTENT)
def permanently_delete_project(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    current_user: User = Depends(get_current_user),
) -> None:
    """
    Eliminar definitivamente un proyecto archivado (único hard-delete).

    Solo el propietario. Retorna 404 si no existe o no pertenece al
    usuario, 400 si el proyecto no está archivado.
    """
    try:
        project_service.delete_user_project_permanent(
            db=db,
            project_id=project_id,
            owner_id=current_user.id,  # type: ignore
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {str(e)}",
        )


@router.get("/{project_id}/documentos")
async def get_project_document(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    current_user: User = Depends(get_current_user),
) -> Optional[AttachmentResponse]:
    """
    Obtener el documento adjunto del proyecto.

    Solo el propietario del proyecto puede acceder al documento.
    Retorna None si no hay documento adjunto.
    Retorna 404 si el proyecto está archivado.
    """
    try:
        _raise_if_project_archived(
            db=db,
            project_id=project_id,
            owner_id=current_user.id,  # type: ignore
        )
        attachment = attachment_service.get_attachment_by_parent(
            db=db,
            parent_type="project",
            parent_id=project_id,
            user_id=current_user.id,  # type: ignore
        )

        if attachment:
            return AttachmentResponse.model_validate(attachment)
        return None

    except Exception:
        raise


@router.post(
    "/{project_id}/rag/reindex",
    status_code=status.HTTP_202_ACCEPTED,
)
def reindex_project_rag(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    background_tasks: BackgroundTasks,
    limit: int = Query(default=50, ge=1, le=200),
    current_user: User = Depends(get_current_user),
) -> dict[str, int]:
    """Reencola el indexado RAG de todos los adjuntos del proyecto.

    Cubre adjuntos colgados del proyecto, de sus fases y de sus tareas. La
    autorización y el paso a `pending` ocurren en la petición; la extracción
    corre en un background task con su propia sesión. Retorna 404 si el
    proyecto no existe o está archivado, 403 si el usuario no es el dueño.
    """
    ids = rag_service.authorize_project_reindex(
        db,
        project_id=project_id,
        user_id=current_user.id,
        limit=limit,
    )
    if ids:
        background_tasks.add_task(rag_service.run_reindex, ids)
    return {"project_id": project_id, "scheduled": len(ids)}


@router.get("/{project_id}/phases", response_model=ProjectWithPhasesResponse)
async def get_project_with_phases(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    current_user: User = Depends(get_current_user),
    request: Request,
    response: Response,
):
    """
    Obtener proyecto con fases, implementando caché HTTP con ETags.

    El cliente puede enviar 'If-None-Match' header con el ETag previo.
    Si el contenido no ha cambiado, retorna 304 Not Modified.
    """
    try:
        project_data = project_service.get_project_with_phases(
            db=db,
            project_id=project_id,
            owner_id=current_user.id,  # type: ignore
        )

        if not project_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Proyecto no encontrado"
            )

        # Generar ETag basado en updated_at del proyecto y el estado de las fases
        # Como las fases no tienen updated_at, usamos una combinación robusta de sus propiedades
        phases_info = ""
        if project_data.phases:
            # Ordenar por ID para consistencia y crear un string único basado en IDs y posiciones
            # Esto detectará cambios en orden, creación y eliminación
            phase_details = sorted([(p.id, p.position) for p in project_data.phases])
            phases_str = json.dumps(phase_details, separators=(",", ":"))
            phases_info = f"-phases-{hashlib.md5(phases_str.encode()).hexdigest()}"

        etag_value = (
            f"{project_data.id}-{project_data.updated_at.timestamp()}{phases_info}"
        )
        etag = hashlib.md5(etag_value.encode()).hexdigest()

        # Verificar si el cliente tiene la versión cacheada
        client_etag = request.headers.get("If-None-Match")
        if client_etag and client_etag.strip('"') == etag:
            # El contenido no ha cambiado
            return Response(status_code=status.HTTP_304_NOT_MODIFIED)

        # Agregar headers de caché
        response.headers["ETag"] = f'"{etag}"'
        response.headers[
            "Cache-Control"
        ] = "no-cache, must-revalidate"  # Forzar revalidación siempre
        response.headers["Last-Modified"] = project_data.updated_at.strftime(
            "%a, %d %b %Y %H:%M:%S GMT"
        )

        return project_data

    except HTTPException:
        raise

    except Exception as e:
        logger.exception("Error in get_project_with_phases")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al obtener el proyecto: {str(e)}",
        )


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    current_user: User = Depends(get_current_user),
) -> ProjectResponse:
    """
    Obtener los detalles de un proyecto específico.

    Solo el propietario del proyecto puede acceder a sus detalles.
    """
    try:
        project = project_service.get_user_project_by_id(
            db=db,
            project_id=project_id,
            owner_id=current_user.id,  # type: ignore
        )
        return project
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {str(e)}",
        )


@router.put("/{project_id}", response_model=ProjectResponse)
def update_project(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    project_in: ProjectUpdate,
    current_user: User = Depends(get_current_user),
) -> ProjectResponse:
    """
    Actualizar un proyecto existente.

    Solo el propietario del proyecto puede actualizarlo.
    Todos los campos son opcionales, solo se actualizarán los campos proporcionados.
    """
    try:
        project = project_service.update_user_project(
            db=db,
            project_id=project_id,
            project_in=project_in,
            owner_id=current_user.id,  # type: ignore
        )
        return project
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {str(e)}",
        )


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    current_user: User = Depends(get_current_user),
) -> None:
    """
    Archivar un proyecto (soft-delete).

    Solo el propietario del proyecto puede archivarlo. La fila se conserva
    con `deleted_at` seteado; el proyecto queda excluido de listados y
    búsquedas pero visible en `GET /archived`. Idempotente: archivar un
    proyecto ya archivado retorna 204.
    """
    try:
        project_service.delete_user_project(
            db=db,
            project_id=project_id,
            owner_id=current_user.id,  # type: ignore
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error interno del servidor: {str(e)}",
        )


@router.get("/{project_id}/descargar-documento")
async def download_project_document(
    *,
    db: Session = Depends(get_db),
    project_id: int,
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """
    Descargar el documento adjunto del proyecto.

    Solo el propietario del proyecto puede descargar el documento.
    El archivo se descargará con su nombre original y el navegador
    iniciará automáticamente la descarga.

    Returns:
        FileResponse: Archivo para descargar

    Raises:
        HTTPException 404: Si el proyecto no existe, está archivado o no tiene documento adjunto
        HTTPException 403: Si el usuario no tiene permisos
        HTTPException 500: Si hay un error al acceder al archivo
    """
    try:
        _raise_if_project_archived(
            db=db,
            project_id=project_id,
            owner_id=current_user.id,  # type: ignore
        )
        # Obtener el documento adjunto del proyecto
        attachment = attachment_service.get_attachment_by_parent(
            db=db,
            parent_type="project",
            parent_id=project_id,
            user_id=current_user.id,  # type: ignore
        )

        if not attachment:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El proyecto no tiene un documento adjunto",
            )

        # Verificar que el archivo existe en el sistema de archivos
        file_path = Path(str(attachment.file_path))
        if not file_path.exists():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El archivo no se encuentra en el sistema",
            )

        # Determinar el tipo MIME según la extensión del archivo
        media_type_map = {
            ".pdf": "application/pdf",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".doc": "application/msword",
        }

        file_extension = file_path.suffix.lower()
        media_type = media_type_map.get(file_extension, "application/octet-stream")

        # Obtener el nombre del archivo como string
        filename = str(attachment.file_name)

        # Encodear el nombre del archivo para el header según RFC 5987
        # Esto maneja correctamente caracteres especiales (acentos, ñ, etc.)
        filename_encoded = quote(filename)

        # Crear el header Content-Disposition con ambos formatos para máxima compatibilidad
        # filename* es el estándar RFC 5987 para caracteres no-ASCII
        content_disposition = (
            f"attachment; "
            f'filename="{filename.encode("ascii", "ignore").decode("ascii")}"; '
            f"filename*=UTF-8''{filename_encoded}"
        )

        # Retornar el archivo para descarga
        return FileResponse(
            path=str(file_path),
            filename=filename,
            media_type=media_type,
            headers={"Content-Disposition": content_disposition},
        )

    except HTTPException:
        raise
    except Exception:
        logger.exception("Error al descargar el documento")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al descargar el documento",
        )
