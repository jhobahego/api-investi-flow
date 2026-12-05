import logging
import os
import tempfile
from pathlib import Path
from typing import NamedTuple, Optional

from fastapi import HTTPException, UploadFile
from sqlalchemy.orm import Session

from app.models.attachment import Attachment, FileType, IndexingStatus
from app.repositories.attachment_repository import AttachmentRepository
from app.repositories.phase_repository import PhaseRepository
from app.repositories.project_repository import ProjectRepository
from app.repositories.task_repository import TaskRepository
from app.schemas.attachment import AttachmentCreate, AttachmentUpdate
from app.services.base import BaseService
from app.services.rag_service import rag_service
from app.utils.file_utils import FileUtils, FileValidationError

logger = logging.getLogger(__name__)


class _AttachmentFileSnapshot(NamedTuple):
    """Estado previo del adjunto para restaurar tras un fallo."""

    file_name: str
    file_type: FileType
    file_size: int
    indexing_status: str
    target_path: Path
    original_bytes: Optional[bytes]
    original_existed: bool


class AttachmentService(BaseService[Attachment, AttachmentCreate, AttachmentUpdate]):
    """Servicio para gestión de adjuntos con validaciones de negocio"""

    def __init__(self):
        self.attachment_repository = AttachmentRepository()
        self.project_repository = ProjectRepository()
        self.phase_repository = PhaseRepository()
        self.task_repository = TaskRepository()
        super().__init__(self.attachment_repository)

    def create_attachment(
        self,
        db: Session,
        file: UploadFile,
        parent_type: str,
        parent_id: int,
        user_id: int,
    ) -> Attachment:
        """
        Crear un nuevo adjunto con validaciones de negocio

        Args:
            db: Sesión de base de datos
            file: Archivo subido
            parent_type: Tipo de padre ('project', 'phase', 'task')
            parent_id: ID del padre
            user_id: ID del usuario que sube el archivo

        Returns:
            Attachment: El adjunto creado

        Raises:
            HTTPException: Si hay errores de validación o permisos
        """
        # Validar que la entidad padre existe y pertenece al propietario
        self._validate_parent_entity(db, parent_type, parent_id, user_id)

        # Validar que no existe un adjunto previo
        if self.attachment_repository.has_attachment(db, parent_id, parent_type):
            raise HTTPException(
                status_code=400,
                detail=f"La {parent_type} ya tiene un documento adjunto.",
            )

        # Obtener información del archivo
        filename, file_size, _ = FileUtils.get_file_info(file)

        # Validar tipo de archivo
        try:
            file_type = FileUtils.validate_file_type(file)
        except FileValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))

        # Validar tamaño del archivo
        try:
            FileUtils.validate_file_size(file_size)
        except FileValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))

        # Generar nombre único y construir ruta
        unique_filename = FileUtils.generate_unique_filename(filename)
        parent_type_plural = self._get_parent_type_plural(parent_type)
        file_path = FileUtils.build_file_path(
            parent_type_plural, parent_id, unique_filename
        )

        # Asegurar que el directorio existe
        FileUtils.ensure_upload_directory()

        # Guardar el archivo
        try:
            self._save_file(file, file_path)
        except Exception as e:
            raise HTTPException(
                status_code=500, detail=f"Error al guardar el archivo: {str(e)}"
            )

        # Crear el registro en la base de datos
        attachment_data = {
            "file_name": filename,
            "file_path": file_path,
            "file_type": file_type,
            "file_size": file_size,
        }

        # Asignar el ID del padre apropiado
        if parent_type == "project":
            attachment_data["project_id"] = parent_id
        elif parent_type == "phase":
            attachment_data["phase_id"] = parent_id
        elif parent_type == "task":
            attachment_data["task_id"] = parent_id

        attachment_create = AttachmentCreate(**attachment_data)

        try:
            attachment = self.attachment_repository.create_attachment(
                db, attachment_create
            )
            db.commit()
            db.refresh(attachment)
            rag_service.enqueue_attachment_text_indexing(attachment)
            return attachment

        except Exception:
            # Si falla la creación en BD, eliminar el archivo
            FileUtils.delete_file(file_path)
            db.rollback()
            logger.exception("Error al crear el registro del adjunto")
            raise HTTPException(
                status_code=500,
                detail="Error al crear el registro del adjunto",
            )

    def get_attachment_by_parent(
        self,
        db: Session,
        parent_type: str,
        parent_id: int,
        user_id: int,
    ) -> Optional[Attachment]:
        """
        Obtener el adjunto de una entidad padre

        Args:
            db: Sesión de base de datos
            parent_type: Tipo de padre ('project', 'phase', 'task')
            parent_id: ID del padre
            user_id: ID del usuario

        Returns:
            Optional[Attachment]: El adjunto o None si no existe

        Raises:
            HTTPException: Si hay errores de validación o permisos
        """
        # Validar que la entidad padre existe y pertenece al usuario
        self._validate_parent_entity(db, parent_type, parent_id, user_id)

        return self.attachment_repository.get_attachment_by_parent(
            db, parent_id, parent_type
        )

    def update_attachment(
        self,
        db: Session,
        attachment_id: int,
        attachment_update: AttachmentUpdate,
        user_id: int,
    ) -> Attachment:
        """
        Actualizar un adjunto existente

        Args:
            db: Sesión de base de datos
            attachment_id: ID del adjunto
            attachment_update: Datos a actualizar
            user_id: ID del usuario

        Returns:
            Attachment: El adjunto actualizado

        Raises:
            HTTPException: Si hay errores de validación o permisos
        """
        # Obtener el adjunto
        attachment = self.attachment_repository.get(db, attachment_id)
        if not attachment:
            raise HTTPException(status_code=404, detail="Adjunto no encontrado")

        # Determinar el tipo y ID del padre
        parent_type, parent_id = self._get_parent_info(attachment)

        # Validar permisos
        self._validate_parent_entity(db, parent_type, parent_id, user_id)

        # Actualizar el adjunto
        updated_attachment = self.attachment_repository.update_attachment(
            db, attachment_id, attachment_update
        )

        if not updated_attachment:
            raise HTTPException(status_code=404, detail="Adjunto no encontrado")

        db.commit()
        db.refresh(updated_attachment)
        return updated_attachment

    def delete_attachment(
        self,
        db: Session,
        attachment_id: int,
        user_id: int,
    ) -> bool:
        """
        Eliminar un adjunto

        Args:
            db: Sesión de base de datos
            attachment_id: ID del adjunto
            user_id: ID del usuario

        Returns:
            bool: True si se eliminó correctamente

        Raises:
            HTTPException: Si hay errores de validación o permisos
        """
        # Obtener el adjunto
        attachment = self.attachment_repository.get(db, attachment_id)
        if not attachment:
            raise HTTPException(status_code=404, detail="Adjunto no encontrado")

        # Determinar el tipo y ID del padre
        parent_type, parent_id = self._get_parent_info(attachment)

        # Validar permisos
        self._validate_parent_entity(db, parent_type, parent_id, user_id)

        # Eliminar el archivo físico
        FileUtils.delete_file(str(attachment.file_path))

        # Eliminar el registro de la base de datos
        deleted = self.attachment_repository.remove(db, id=attachment_id)

        if deleted:
            db.commit()
            return True

        db.rollback()
        raise HTTPException(status_code=500, detail="Error al eliminar el adjunto")

    def replace_attachment(
        self,
        db: Session,
        file: UploadFile,
        parent_type: str,
        parent_id: int,
        user_id: int,
    ) -> Attachment:
        """
        Reemplazar un documento existente

        Args:
            db: Sesión de base de datos
            file: Nuevo archivo
            parent_type: Tipo de padre ('project', 'phase', 'task')
            parent_id: ID del padre
            user_id: ID del usuario

        Returns:
            Attachment: El nuevo adjunto

        Raises:
            HTTPException: Si hay errores de validación o permisos
        """
        # 1. Validar que la entidad padre existe y pertenece al usuario
        self._validate_parent_entity(db, parent_type, parent_id, user_id)

        # 2. Obtener el adjunto existente
        existing_attachment = self.attachment_repository.get_attachment_by_parent(
            db, parent_id, parent_type
        )

        if not existing_attachment:
            raise HTTPException(
                status_code=404,
                detail=f"No existe un documento adjunto para esta {parent_type}",
            )

        # 3. Obtener información del archivo y validar tipo/tamaño
        filename, file_size, _ = FileUtils.get_file_info(file)

        # Validar tipo de archivo
        try:
            file_type = FileUtils.validate_file_type(file)
        except FileValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))

        # Validar tamaño del archivo
        try:
            FileUtils.validate_file_size(file_size)
        except FileValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))

        # 4. Generar nombre único y construir ruta para el nuevo archivo
        unique_filename = FileUtils.generate_unique_filename(filename)
        parent_type_plural = self._get_parent_type_plural(parent_type)
        new_file_path = FileUtils.build_file_path(
            parent_type_plural, parent_id, unique_filename
        )

        # Asegurar que el directorio existe
        FileUtils.ensure_upload_directory()

        # 5. Guardar nuevo archivo en ruta única
        try:
            self._save_file(file, new_file_path)
        except Exception as e:
            raise HTTPException(
                status_code=500, detail=f"Error al guardar el archivo: {str(e)}"
            )

        # Guardamos la ruta anterior para eliminarla después del commit
        old_file_path = str(existing_attachment.file_path)

        # 6. Actualizar el mismo registro del adjunto (file_name, file_path, file_type, file_size)
        existing_attachment.file_name = filename
        existing_attachment.file_path = new_file_path
        existing_attachment.file_type = file_type
        existing_attachment.file_size = file_size

        # 7. Commit; si falla, borrar el nuevo archivo y rollback
        try:
            db.add(existing_attachment)
            db.commit()
            db.refresh(existing_attachment)
        except Exception:
            # Eliminar el nuevo archivo que acabamos de guardar
            FileUtils.delete_file(new_file_path)
            db.rollback()
            logger.exception("Error al actualizar el registro del adjunto")
            raise HTTPException(
                status_code=500,
                detail="Error al actualizar el registro del adjunto",
            )

        # 8. Luego de commit, borrar el archivo anterior
        if not FileUtils.delete_file(old_file_path):
            # No fallamos la petición si no se puede borrar el archivo anterior físico, pero lo logueamos.
            logger.warning(f"No se pudo eliminar el archivo anterior {old_file_path}")

        rag_service.enqueue_attachment_text_indexing(existing_attachment)
        return existing_attachment

    def replace_attachment_file(
        self, db: Session, attachment: Attachment, file: UploadFile
    ) -> Attachment:
        """
        Restaurar el archivo físico de un adjunto en su ruta almacenada

        Reutiliza la ruta existente del adjunto para recuperar documentos cuyo
        archivo se perdió del disco, sin crear un registro nuevo.

        Args:
            db: Sesión de base de datos
            attachment: Adjunto existente cuyo archivo se va a reemplazar
            file: Archivo subido con el contenido de origen

        Returns:
            Attachment: El adjunto actualizado

        Raises:
            HTTPException: Si hay errores de validación o de guardado
        """
        # Validar todo antes de escribir bytes o cambiar metadatos
        filename, file_size, target_path = self._validate_replacement_upload(
            attachment, file
        )

        # Asegurar que el directorio base existe
        FileUtils.ensure_upload_directory()
        target_path.parent.mkdir(parents=True, exist_ok=True)

        # Respaldar el archivo previo para poder restaurarlo si algo falla
        original_bytes = self._read_original_file(target_path)
        original_existed = original_bytes is not None

        # Stagear los bytes subidos por separado; nunca escribir directo en el destino
        staged_fd, staged_name = tempfile.mkstemp(
            dir=str(target_path.parent),
            prefix=f".{target_path.name}.",
            suffix=".staging",
        )
        os.close(staged_fd)
        staged_path = Path(staged_name)

        snapshot = _AttachmentFileSnapshot(
            file_name=attachment.file_name,
            file_type=attachment.file_type,
            file_size=attachment.file_size,
            indexing_status=attachment.indexing_status,
            target_path=target_path,
            original_bytes=original_bytes,
            original_existed=original_existed,
        )

        committed = False
        try:
            # Escribir los bytes en el temporal staged (fallo de escritura -> restaurar)
            self._save_file(file, str(staged_path))

            attachment.file_name = filename
            attachment.file_size = file_size
            attachment.indexing_status = IndexingStatus.PENDING.value

            # Actualizar metadatos (fallo de commit -> restaurar archivo y metadata)
            db.add(attachment)
            db.commit()
            committed = True

            # Dejar el reemplazo en su lugar solo después de que la actualización
            # se aplicó con éxito; la ruta almacenada no cambia
            os.replace(staged_path, target_path)

            db.refresh(attachment)
            return attachment
        except Exception as e:
            logger.exception("Error al reemplazar el archivo del adjunto")
            self._restore_after_replacement_failure(
                db, attachment, snapshot, committed=committed
            )
            raise HTTPException(
                status_code=500,
                detail="Error al actualizar el registro del adjunto",
            ) from e
        finally:
            staged_path.unlink(missing_ok=True)

    def _validate_replacement_upload(
        self, attachment: Attachment, file: UploadFile
    ) -> tuple[str, int, Path]:
        """Validar la subida antes de escribir bytes o cambiar metadatos."""
        filename, file_size, _ = FileUtils.get_file_info(file)

        # Rechazar subidas vacías antes de escribir bytes o cambiar metadatos
        if file_size == 0:
            raise HTTPException(
                status_code=400, detail="El archivo no puede estar vacío"
            )

        try:
            FileUtils.validate_file_size(file_size)
        except FileValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))

        # Rechazar nombres con formato heredado .doc antes de guardar
        uploaded_suffix = Path(filename).suffix.lower()
        if uploaded_suffix == ".doc":
            raise HTTPException(
                status_code=400,
                detail="El formato .doc no está permitido. Use PDF o DOCX",
            )

        try:
            FileUtils.validate_file_type(file)
        except FileValidationError as e:
            raise HTTPException(status_code=400, detail=str(e))

        # El formato subido debe coincidir con el sufijo de la ruta almacenada
        target_path = Path(str(attachment.file_path))
        stored_suffix = target_path.suffix.lower()
        if stored_suffix not in (".pdf", ".docx") or uploaded_suffix != stored_suffix:
            raise HTTPException(
                status_code=400,
                detail=(
                    "El formato del archivo no coincide con la ruta almacenada: "
                    f"se requiere restaurar {stored_suffix or 'sin extensión'}"
                ),
            )

        return filename, file_size, target_path

    @staticmethod
    def _read_original_file(target_path: Path) -> Optional[bytes]:
        """Leer el contenido previo para restaurarlo; None si no existía."""
        if not target_path.exists():
            return None
        try:
            return target_path.read_bytes()
        except OSError as e:
            raise HTTPException(
                status_code=500,
                detail="No se pudo respaldar el archivo actual",
            ) from e

    def _restore_after_replacement_failure(
        self,
        db: Session,
        attachment: Attachment,
        snapshot: "_AttachmentFileSnapshot",
        *,
        committed: bool,
    ) -> None:
        """Restaurar el archivo previo y la metadata tras un fallo de escritura o commit."""
        self._restore_file(
            snapshot.target_path, snapshot.original_existed, snapshot.original_bytes
        )
        attachment.file_name = snapshot.file_name
        attachment.file_type = snapshot.file_type
        attachment.file_size = snapshot.file_size
        attachment.indexing_status = snapshot.indexing_status
        try:
            db.rollback()
        except Exception:
            logger.exception("Error al revertir la transacción")
        if not committed:
            return
        # Deshacer el cambio de metadatos ya confirmado y restaurar el estado previo
        try:
            db.add(attachment)
            db.commit()
        except Exception:
            logger.exception("Error al restaurar el registro del adjunto")
            try:
                db.rollback()
            except Exception:
                logger.exception("Error al revertir la restauración")

    @staticmethod
    def _restore_file(
        target_path: Path, original_existed: bool, original_bytes: Optional[bytes]
    ) -> None:
        """Restaurar el archivo previo tras un fallo de escritura o commit."""
        try:
            if original_existed:
                target_path.write_bytes(
                    original_bytes if original_bytes is not None else b""
                )
            else:
                target_path.unlink(missing_ok=True)
        except OSError:
            logger.exception("No se pudo restaurar el archivo previo %s", target_path)

    def _validate_parent_entity(
        self, db: Session, parent_type: str, parent_id: int, user_id: int
    ) -> None:
        """
        Validar que la entidad padre existe y pertenece al usuario

        Args:
            db: Sesión de base de datos
            parent_type: Tipo de padre
            parent_id: ID del padre
            user_id: ID del usuario

        Raises:
            HTTPException: Si la entidad no existe o no pertenece al usuario
        """
        entity_map = {
            "project": (self.project_repository, "Proyecto"),
            "phase": (self.phase_repository, "Fase"),
            "task": (self.task_repository, "Tarea"),
        }
        if parent_type not in entity_map:
            raise HTTPException(
                status_code=400,
                detail="Tipo de entidad padre no válido. Use: 'project', 'phase' o 'task'",
            )

        repository, entity_name = entity_map[parent_type]
        entity = repository.get(db, parent_id)

        if not entity:
            raise HTTPException(status_code=404, detail=f"{entity_name} no encontrado")

        # Verificar permisos según el tipo de entidad
        if parent_type == "project":
            # Para proyectos, verificar owner_id
            if hasattr(entity, "owner_id") and getattr(entity, "owner_id") != user_id:
                raise HTTPException(
                    status_code=403,
                    detail=f"No tiene permisos para acceder a este {entity_name.lower()}",
                )
            return

        if parent_type == "phase":
            # Para fases, verificar que el proyecto padre pertenezca al usuario
            if hasattr(entity, "project_id"):
                project = self.project_repository.get(db, getattr(entity, "project_id"))
                if project and hasattr(project, "owner_id"):
                    if getattr(project, "owner_id") != user_id:
                        raise HTTPException(
                            status_code=403,
                            detail=f"No tiene permisos para acceder a esta {entity_name.lower()}",
                        )
                elif not project:
                    raise HTTPException(
                        status_code=403,
                        detail=f"No tiene permisos para acceder a esta {entity_name.lower()}",
                    )
            return

        # Para tareas, verificar que la fase padre pertenezca a un proyecto del usuario
        if hasattr(entity, "phase_id"):
            phase = self.phase_repository.get(db, getattr(entity, "phase_id"))
            if phase and hasattr(phase, "project_id"):
                project = self.project_repository.get(db, getattr(phase, "project_id"))
                if project and hasattr(project, "owner_id"):
                    if getattr(project, "owner_id") != user_id:
                        raise HTTPException(
                            status_code=403,
                            detail=f"No tiene permisos para acceder a esta {entity_name.lower()}",
                        )
                elif not project:
                    raise HTTPException(
                        status_code=403,
                        detail=f"No tiene permisos para acceder a esta {entity_name.lower()}",
                    )

    def _get_parent_info(self, attachment: Attachment) -> tuple[str, int]:
        """
        Obtener información del padre de un adjunto

        Args:
            attachment: El adjunto

        Returns:
            tuple[str, int]: (tipo_padre, id_padre)
        """
        if attachment.project_id is not None:
            return "project", attachment.project_id  # type: ignore
        elif attachment.phase_id is not None:
            return "phase", attachment.phase_id  # type: ignore
        elif attachment.task_id is not None:
            return "task", attachment.task_id  # type: ignore
        else:
            raise ValueError("Adjunto sin entidad padre válida")

    def _get_parent_type_plural(self, parent_type: str) -> str:
        """
        Obtener la forma plural del tipo de padre para rutas de archivos

        Args:
            parent_type: Tipo de padre

        Returns:
            str: Forma plural
        """
        parent_type_map = {
            "project": "projects",
            "phase": "phases",
            "task": "tasks",
        }
        try:
            return parent_type_map[parent_type]
        except KeyError as exc:
            raise ValueError(f"Tipo de padre no válido: {parent_type}") from exc

    def _save_file(self, file: UploadFile, file_path: str) -> None:
        """
        Guardar el archivo en el sistema de archivos

        Args:
            file: Archivo a guardar
            file_path: Ruta donde guardar el archivo

        Raises:
            Exception: Si hay error al guardar el archivo
        """
        try:
            # Crear directorios si no existen
            Path(file_path).parent.mkdir(parents=True, exist_ok=True)

            # Guardar el archivo
            with open(file_path, "wb") as buffer:
                file.file.seek(0)  # Asegurar que estamos al inicio del archivo
                buffer.write(file.file.read())
        except Exception as e:
            raise Exception(f"Error al guardar archivo: {str(e)}")


# Instancia del servicio para usar en endpoints
attachment_service = AttachmentService()
