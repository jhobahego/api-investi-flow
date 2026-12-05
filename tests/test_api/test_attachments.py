import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.database import Base
from app.models.attachment import Attachment
from tests.test_db_config import TestingSessionLocal, client, engine


@pytest.fixture(autouse=True)
def setup_database():
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


class TestAttachmentEndpoints:
    """Pruebas para los endpoints de adjuntos"""

    # Contador para generar números de teléfono únicos
    _phone_counter = 0

    def create_test_user_and_login(self, email="testuser@example.com", phone=None):
        """Helper para crear un usuario de prueba y hacer login"""
        if phone is None:
            # Generar número único incrementando el contador
            TestAttachmentEndpoints._phone_counter += 1
            phone = f"+57300123{TestAttachmentEndpoints._phone_counter:04d}"

        user_data = {
            "email": email,
            "full_name": "Test User",
            "password": "Test123456",
            "phone_number": phone,
        }

        # Crear usuario
        register_response = client.post("/api/v1/auth/register", json=user_data)
        assert register_response.status_code == 201

        # Hacer login
        login_data = {"username": email, "password": "Test123456"}
        login_response = client.post("/api/v1/auth/login", data=login_data)
        assert login_response.status_code == 200

        token = login_response.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        user_id = register_response.json()["id"]

        return headers, user_id

    def create_test_project(self, headers, name="Test Project"):
        """Helper para crear un proyecto de prueba"""
        project_data = {"name": name, "description": "Test project description"}

        response = client.post("/api/v1/proyectos/", json=project_data, headers=headers)
        assert response.status_code == 201
        return response.json()

    def create_test_phase(self, headers, project_id, name="Test Phase Name"):
        """Helper para crear una fase de prueba"""
        phase_data = {
            "name": name,  # Al menos 5 caracteres
            "description": "Test phase description",
            "project_id": project_id,
            "position": 1,  # Campo requerido
        }

        response = client.post("/api/v1/fases/", json=phase_data, headers=headers)
        assert response.status_code == 201
        return response.json()

    def create_test_task(self, headers, phase_id, title="Test Task Title"):
        """Helper para crear una tarea de prueba"""
        task_data = {
            "title": title,  # Campo correcto según el esquema (al menos 5 caracteres)
            "description": "Test task description",
            "phase_id": phase_id,
            "position": 1,  # Campo requerido
        }

        response = client.post("/api/v1/tareas/", json=task_data, headers=headers)
        assert response.status_code == 201
        return response.json()

    def create_test_pdf_file(self, filename="test.pdf", content=b"fake pdf content"):
        """Helper para crear un archivo PDF de prueba"""
        return (filename, io.BytesIO(content), "application/pdf")

    def create_test_docx_file(self, filename="test.docx", content=b"fake docx content"):
        """Helper para crear un archivo DOCX de prueba"""
        return (
            filename,
            io.BytesIO(content),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

    def create_test_invalid_file(self, filename="test.txt", content=b"invalid file"):
        """Helper para crear un archivo inválido"""
        return (filename, io.BytesIO(content), "text/plain")

    # Tests para endpoints de proyectos
    def test_upload_document_to_project_success_pdf(self):
        """Probar subida exitosa de PDF a proyecto"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Preparar archivo de prueba
        file_data = self.create_test_pdf_file("project_document.pdf")

        # Subir documento
        response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )

        assert response.status_code == 201
        data = response.json()
        assert data["file_name"] == "project_document.pdf"
        assert data["file_type"] == "pdf"
        assert data["project_id"] == project["id"]
        assert data["phase_id"] is None
        assert data["task_id"] is None
        assert "file_path" in data
        assert "file_size" in data
        assert "id" in data

    def test_upload_document_returns_pending_indexing_status(self):
        """La subida expone el estado de indexación (pending si no se encola)"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        file_data = self.create_test_pdf_file("status_document.pdf")

        with patch(
            "app.services.rag_service.rag_service.enqueue_attachment_text_indexing",
            return_value=False,
        ):
            response = client.post(
                f"/api/v1/proyectos/{project['id']}/documentos",
                headers=headers,
                files={"file": file_data},
            )

        assert response.status_code == 201
        assert response.json()["indexing_status"] == "pending"

    def test_upload_document_to_project_success_docx(self):
        """Probar subida exitosa de DOCX a proyecto"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Preparar archivo de prueba
        file_data = self.create_test_docx_file("project_document.docx")

        # Subir documento
        response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )

        assert response.status_code == 201
        data = response.json()
        assert data["file_name"] == "project_document.docx"
        assert data["file_type"] == "docx"
        assert data["project_id"] == project["id"]

    def test_upload_document_to_project_invalid_file_type(self):
        """Probar subida de tipo de archivo inválido a proyecto"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Preparar archivo inválido
        file_data = self.create_test_invalid_file("invalid.txt")

        # Intentar subir documento
        response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )

        assert response.status_code == 400
        assert "Tipo de archivo no permitido" in response.json()["detail"]

    def test_upload_document_to_project_file_too_large(self):
        """Probar subida de archivo muy grande a proyecto"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Crear archivo grande (simular 60MB)
        large_content = b"x" * (60 * 1024 * 1024)  # 60MB
        file_data = self.create_test_pdf_file("large.pdf", large_content)

        # Intentar subir documento
        response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )

        assert response.status_code == 400
        assert "demasiado grande" in response.json()["detail"]

    def test_upload_document_to_project_already_exists(self):
        """Probar subida cuando ya existe un documento"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Subir primer documento
        file_data1 = self.create_test_pdf_file("first.pdf")
        response1 = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )
        assert response1.status_code == 201

        # Intentar subir segundo documento
        file_data2 = self.create_test_pdf_file("second.pdf")
        response2 = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )

        assert response2.status_code == 400
        assert "ya tiene un documento adjunto" in response2.json()["detail"]

    def test_upload_document_to_project_not_found(self):
        """Probar subida a proyecto que no existe"""
        headers, user_id = self.create_test_user_and_login()

        file_data = self.create_test_pdf_file("test.pdf")

        response = client.post(
            "/api/v1/proyectos/999999/documentos",
            headers=headers,
            files={"file": file_data},
        )

        assert response.status_code == 404
        assert "no encontrado" in response.json()["detail"]

    def test_upload_document_to_project_without_auth(self):
        """Probar subida sin autenticación"""
        file_data = self.create_test_pdf_file("test.pdf")

        response = client.post(
            "/api/v1/proyectos/1/documentos", files={"file": file_data}
        )

        assert response.status_code == 401

    def test_upload_document_to_project_other_user(self):
        """Probar subida a proyecto de otro usuario"""
        # Crear primer usuario y proyecto
        headers1, _ = self.create_test_user_and_login(
            "user1@example.com", "+573001234567"
        )
        project = self.create_test_project(headers1)

        # Crear segundo usuario
        headers2, _ = self.create_test_user_and_login(
            "user2@example.com", "+573001234568"
        )

        # Intentar subir documento con segundo usuario
        file_data = self.create_test_pdf_file("test.pdf")
        response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers2,
            files={"file": file_data},
        )

        assert response.status_code == 403
        assert "No tiene permisos" in response.json()["detail"]

    def test_get_document_from_project_success(self):
        """Probar obtención exitosa de documento de proyecto"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Subir documento
        file_data = self.create_test_pdf_file("test.pdf")
        upload_response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )
        assert upload_response.status_code == 201

        # Obtener documento
        response = client.get(
            f"/api/v1/proyectos/{project['id']}/documentos", headers=headers
        )

        assert response.status_code == 200
        data = response.json()
        assert data["file_name"] == "test.pdf"
        assert data["file_type"] == "pdf"
        assert data["project_id"] == project["id"]

    def test_get_document_from_project_not_found(self):
        """Probar obtención cuando no hay documento"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        response = client.get(
            f"/api/v1/proyectos/{project['id']}/documentos", headers=headers
        )

        assert response.status_code == 200
        assert (
            response.json() is None
        )  # El endpoint retorna null cuando no hay documento (debería retorno 404?)

    def test_get_document_from_project_other_user(self):
        """Probar obtención por otro usuario"""
        # Crear primer usuario y proyecto con documento
        headers1, _ = self.create_test_user_and_login(
            "user1@example.com", "+573001234569"
        )
        project = self.create_test_project(headers1)

        file_data = self.create_test_pdf_file("test.pdf")
        client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers1,
            files={"file": file_data},
        )

        # Crear segundo usuario
        headers2, _ = self.create_test_user_and_login(
            "user2@example.com", "+573001234570"
        )

        # Intentar obtener documento
        response = client.get(
            f"/api/v1/proyectos/{project['id']}/documentos", headers=headers2
        )

        assert response.status_code == 403

    # Tests para endpoints de fases
    def test_upload_document_to_phase_success(self):
        """Probar subida exitosa de documento a fase"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])

        file_data = self.create_test_pdf_file("phase_document.pdf")

        response = client.post(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )

        assert response.status_code == 201
        data = response.json()
        assert data["file_name"] == "phase_document.pdf"
        assert data["phase_id"] == phase["id"]
        assert data["project_id"] is None

    def test_get_document_from_phase_success(self):
        """Probar obtención exitosa de documento de fase"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])

        # Subir documento
        file_data = self.create_test_pdf_file("phase_test.pdf")
        upload_response = client.post(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )
        assert upload_response.status_code == 201

        # Obtener documento
        response = client.get(
            f"/api/v1/fases/{phase['id']}/documentos", headers=headers
        )

        assert response.status_code == 200
        data = response.json()
        assert data["file_name"] == "phase_test.pdf"
        assert data["phase_id"] == phase["id"]

    # Tests para endpoints de tareas
    def test_upload_document_to_task_success(self):
        """Probar subida exitosa de documento a tarea"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])
        task = self.create_test_task(headers, phase["id"])

        file_data = self.create_test_pdf_file("task_document.pdf")

        response = client.post(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )

        assert response.status_code == 201
        data = response.json()
        assert data["file_name"] == "task_document.pdf"
        assert data["task_id"] == task["id"]
        assert data["project_id"] is None
        assert data["phase_id"] is None

    def test_get_document_from_task_success(self):
        """Probar obtención exitosa de documento de tarea"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])
        task = self.create_test_task(headers, phase["id"])

        # Subir documento
        file_data = self.create_test_pdf_file("task_test.pdf")
        upload_response = client.post(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )
        assert upload_response.status_code == 201

        # Obtener documento
        response = client.get(
            f"/api/v1/tareas/{task['id']}/documentos", headers=headers
        )

        assert response.status_code == 200
        data = response.json()
        assert data["file_name"] == "task_test.pdf"
        assert data["task_id"] == task["id"]

    # Tests para validaciones de autorización
    def test_upload_document_authorization_validation(self):
        """Probar que solo el propietario puede subir documentos"""
        # Usuario 1 crea proyecto
        headers1, _ = self.create_test_user_and_login(
            "owner@example.com", "+573001234571"
        )
        project = self.create_test_project(headers1)

        # Usuario 2 intenta subir documento
        headers2, _ = self.create_test_user_and_login(
            "other@example.com", "+573001234572"
        )
        file_data = self.create_test_pdf_file("unauthorized.pdf")

        response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers2,
            files={"file": file_data},
        )

        assert response.status_code == 403

    def test_integrity_one_document_per_entity(self):
        """Probar que solo puede haber un documento por entidad"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Subir primer documento
        file_data1 = self.create_test_pdf_file("first.pdf")
        response1 = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )
        assert response1.status_code == 201

        # Intentar subir segundo documento (debe fallar)
        file_data2 = self.create_test_pdf_file("second.pdf")
        response2 = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )

        assert response2.status_code == 400
        assert "ya tiene un documento adjunto" in response2.json()["detail"]

    def test_file_validation_extensions(self):
        """Probar validación de extensiones de archivo"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Probar archivo con extensión inválida
        invalid_extensions = [
            ("test.txt", "text/plain"),
            ("test.jpg", "image/jpeg"),
            (
                "test.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ),
            (
                "test.pptx",
                "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ),
        ]

        for filename, content_type in invalid_extensions:
            file_data = (filename, io.BytesIO(b"content"), content_type)

            response = client.post(
                f"/api/v1/proyectos/{project['id']}/documentos",
                headers=headers,
                files={"file": file_data},
            )

            assert response.status_code == 400, f"Failed for {filename}"
            assert "Tipo de archivo no permitido" in response.json()["detail"]

    def test_file_validation_size_limits(self):
        """Probar validación de límites de tamaño"""
        headers, user_id = self.create_test_user_and_login()
        # En un entorno de prueba, archivos muy grandes pueden causar problemas de memoria
        # Esta prueba se realiza mejor con mocks (ver test_file_size_validation_mocked)
        pass

    @patch("app.utils.file_utils.FileUtils.validate_file_size")
    def test_file_size_validation_mocked(self, mock_validate_size):
        """Probar validación de tamaño con mock (para evitar problemas de memoria)"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Configurar mock para simular archivo muy grande
        from app.utils.file_utils import FileValidationError

        mock_validate_size.side_effect = FileValidationError(
            "El archivo es demasiado grande"
        )

        file_data = self.create_test_pdf_file("large.pdf")

        response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )

        assert response.status_code == 400
        assert "demasiado grande" in response.json()["detail"]

    def test_missing_file_parameter(self):
        """Probar cuando no se envía el parámetro file"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Enviar sin archivo
        response = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos", headers=headers
        )

        assert response.status_code == 422  # Unprocessable Entity

    def test_empty_file(self):
        """Probar con archivo vacío"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Archivo vacío
        file_data = self.create_test_pdf_file("empty.pdf", b"")

        # El archivo vacío debería causar un error interno por validación de esquema
        with pytest.raises(Exception):  # Capturar la excepción de validación
            client.post(
                f"/api/v1/proyectos/{project['id']}/documentos",
                headers=headers,
                files={"file": file_data},
            )

    def test_cross_entity_document_isolation(self):
        """Probar que los documentos están aislados entre entidades"""
        headers, user_id = self.create_test_user_and_login()

        # Crear proyecto, fase y tarea
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])
        task = self.create_test_task(headers, phase["id"])

        # Subir documento a cada entidad (debería ser posible)
        project_file = self.create_test_pdf_file("project.pdf")
        phase_file = self.create_test_pdf_file("phase.pdf")
        task_file = self.create_test_pdf_file("task.pdf")

        # Subir a proyecto
        response1 = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": project_file},
        )
        assert response1.status_code == 201

        # Subir a fase
        response2 = client.post(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": phase_file},
        )
        assert response2.status_code == 201

        # Subir a tarea
        response3 = client.post(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": task_file},
        )
        assert response3.status_code == 201

        # Verificar que cada entidad tiene su propio documento
        project_doc = client.get(
            f"/api/v1/proyectos/{project['id']}/documentos", headers=headers
        )
        phase_doc = client.get(
            f"/api/v1/fases/{phase['id']}/documentos", headers=headers
        )
        task_doc = client.get(
            f"/api/v1/tareas/{task['id']}/documentos", headers=headers
        )

        assert project_doc.status_code == 200
        assert phase_doc.status_code == 200
        assert task_doc.status_code == 200

        assert project_doc.json()["file_name"] == "project.pdf"
        assert phase_doc.json()["file_name"] == "phase.pdf"
        assert task_doc.json()["file_name"] == "task.pdf"

    def test_replace_project_document_success(self):
        """Probar reemplazo exitoso de documento en proyecto"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # 1. Subir primer documento
        file_data1 = self.create_test_pdf_file("original.pdf")
        response1 = client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )
        assert response1.status_code == 201
        doc1 = response1.json()

        # 2. Reemplazar documento
        file_data2 = self.create_test_pdf_file("replaced.pdf")
        response2 = client.put(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response2.status_code == 200
        doc2 = response2.json()

        # 3. Validar
        assert doc2["file_name"] == "replaced.pdf"
        assert doc2["id"] == doc1["id"]  # Debe mantener el mismo registro

        # 4. Verificar obtención
        response3 = client.get(
            f"/api/v1/proyectos/{project['id']}/documentos", headers=headers
        )
        assert response3.status_code == 200
        assert response3.json()["file_name"] == "replaced.pdf"

    def test_replace_phase_document_success(self):
        """Probar reemplazo exitoso de documento en fase"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])

        # 1. Subir primer documento
        file_data1 = self.create_test_pdf_file("original_phase.pdf")
        response1 = client.post(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )
        assert response1.status_code == 201
        doc1 = response1.json()

        # 2. Reemplazar documento
        file_data2 = self.create_test_pdf_file("replaced_phase.pdf")
        response2 = client.put(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response2.status_code == 200
        doc2 = response2.json()

        # 3. Validar
        assert doc2["file_name"] == "replaced_phase.pdf"
        assert doc2["id"] == doc1["id"]

    def test_replace_task_document_success(self):
        """Probar reemplazo exitoso de documento en tarea"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])
        task = self.create_test_task(headers, phase["id"])

        # 1. Subir primer documento
        file_data1 = self.create_test_pdf_file("original_task.pdf")
        response1 = client.post(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )
        assert response1.status_code == 201
        doc1 = response1.json()

        # 2. Reemplazar documento
        file_data2 = self.create_test_pdf_file("replaced_task.pdf")
        response2 = client.put(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response2.status_code == 200
        doc2 = response2.json()

        # 3. Validar
        assert doc2["file_name"] == "replaced_task.pdf"
        assert doc2["id"] == doc1["id"]

    def test_replace_document_not_found(self):
        """Probar error 404 al intentar reemplazar sin adjunto previo"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        file_data = self.create_test_pdf_file("replaced.pdf")
        response = client.put(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )
        assert response.status_code == 404
        assert "No existe un documento adjunto" in response.json()["detail"]

    def test_replace_document_permission_denied(self):
        """Probar error 403 al intentar reemplazar documento de otro usuario"""
        # Usuario 1 crea proyecto y sube documento
        headers1, _ = self.create_test_user_and_login(
            "user1@example.com", "+573001234991"
        )
        project = self.create_test_project(headers1)

        file_data1 = self.create_test_pdf_file("original.pdf")
        client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers1,
            files={"file": file_data1},
        )

        # Usuario 2 intenta reemplazarlo
        headers2, _ = self.create_test_user_and_login(
            "user2@example.com", "+573001234992"
        )
        file_data2 = self.create_test_pdf_file("replaced.pdf")
        response = client.put(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers2,
            files={"file": file_data2},
        )
        assert response.status_code == 403

    def test_replace_document_invalid_type(self):
        """Probar error 400 al reemplazar con tipo de archivo inválido"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Subir original
        file_data1 = self.create_test_pdf_file("original.pdf")
        client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )

        # Reemplazar con txt inválido
        file_data2 = self.create_test_invalid_file("invalid.txt")
        response = client.put(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response.status_code == 400
        assert "Tipo de archivo no permitido" in response.json()["detail"]

    @patch("app.utils.file_utils.FileUtils.validate_file_size")
    def test_replace_document_file_too_large(self, mock_validate_size):
        """Probar error 400 al reemplazar con archivo muy grande"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)

        # Subir original
        file_data1 = self.create_test_pdf_file("original.pdf")
        client.post(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )

        # Reemplazar con archivo grande simula error
        from app.utils.file_utils import FileValidationError

        mock_validate_size.side_effect = FileValidationError(
            "El archivo es demasiado grande"
        )

        file_data2 = self.create_test_pdf_file("large.pdf")
        response = client.put(
            f"/api/v1/proyectos/{project['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response.status_code == 400
        assert "demasiado grande" in response.json()["detail"]

    def test_replace_phase_document_not_found(self):
        """Probar error 404 en fase al reemplazar sin adjunto previo"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])

        file_data = self.create_test_pdf_file("replaced_phase.pdf")
        response = client.put(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )
        assert response.status_code == 404
        assert "No existe un documento adjunto" in response.json()["detail"]

    def test_replace_phase_document_permission_denied(self):
        """Probar error 403 en fase al reemplazar documento de otro usuario"""
        headers1, _ = self.create_test_user_and_login(
            "phase_user1@example.com", "+573001234993"
        )
        project = self.create_test_project(headers1)
        phase = self.create_test_phase(headers1, project["id"])

        file_data1 = self.create_test_pdf_file("original_phase.pdf")
        client.post(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers1,
            files={"file": file_data1},
        )

        headers2, _ = self.create_test_user_and_login(
            "phase_user2@example.com", "+573001234994"
        )
        file_data2 = self.create_test_pdf_file("replaced_phase.pdf")
        response = client.put(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers2,
            files={"file": file_data2},
        )
        assert response.status_code == 403

    def test_replace_phase_document_invalid_type(self):
        """Probar error 400 en fase al reemplazar con tipo inválido"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])

        file_data1 = self.create_test_pdf_file("original_phase.pdf")
        client.post(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )

        file_data2 = self.create_test_invalid_file("invalid_phase.txt")
        response = client.put(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response.status_code == 400
        assert "Tipo de archivo no permitido" in response.json()["detail"]

    @patch("app.utils.file_utils.FileUtils.validate_file_size")
    def test_replace_phase_document_file_too_large(self, mock_validate_size):
        """Probar error 400 en fase al reemplazar con archivo muy grande"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])

        file_data1 = self.create_test_pdf_file("original_phase.pdf")
        client.post(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )

        from app.utils.file_utils import FileValidationError

        mock_validate_size.side_effect = FileValidationError(
            "El archivo es demasiado grande"
        )

        file_data2 = self.create_test_pdf_file("large_phase.pdf")
        response = client.put(
            f"/api/v1/fases/{phase['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response.status_code == 400
        assert "demasiado grande" in response.json()["detail"]

    def test_replace_task_document_not_found(self):
        """Probar error 404 en tarea al reemplazar sin adjunto previo"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])
        task = self.create_test_task(headers, phase["id"])

        file_data = self.create_test_pdf_file("replaced_task.pdf")
        response = client.put(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data},
        )
        assert response.status_code == 404
        assert "No existe un documento adjunto" in response.json()["detail"]

    def test_replace_task_document_permission_denied(self):
        """Probar error 403 en tarea al reemplazar documento de otro usuario"""
        headers1, _ = self.create_test_user_and_login(
            "task_user1@example.com", "+573001234995"
        )
        project = self.create_test_project(headers1)
        phase = self.create_test_phase(headers1, project["id"])
        task = self.create_test_task(headers1, phase["id"])

        file_data1 = self.create_test_pdf_file("original_task.pdf")
        client.post(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers1,
            files={"file": file_data1},
        )

        headers2, _ = self.create_test_user_and_login(
            "task_user2@example.com", "+573001234996"
        )
        file_data2 = self.create_test_pdf_file("replaced_task.pdf")
        response = client.put(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers2,
            files={"file": file_data2},
        )
        assert response.status_code == 403

    def test_replace_task_document_invalid_type(self):
        """Probar error 400 en tarea al reemplazar con tipo inválido"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])
        task = self.create_test_task(headers, phase["id"])

        file_data1 = self.create_test_pdf_file("original_task.pdf")
        client.post(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )

        file_data2 = self.create_test_invalid_file("invalid_task.txt")
        response = client.put(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response.status_code == 400
        assert "Tipo de archivo no permitido" in response.json()["detail"]

    @patch("app.utils.file_utils.FileUtils.validate_file_size")
    def test_replace_task_document_file_too_large(self, mock_validate_size):
        """Probar error 400 en tarea al reemplazar con archivo muy grande"""
        headers, user_id = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        phase = self.create_test_phase(headers, project["id"])
        task = self.create_test_task(headers, phase["id"])

        file_data1 = self.create_test_pdf_file("original_task.pdf")
        client.post(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data1},
        )

        from app.utils.file_utils import FileValidationError

        mock_validate_size.side_effect = FileValidationError(
            "El archivo es demasiado grande"
        )

        file_data2 = self.create_test_pdf_file("large_task.pdf")
        response = client.put(
            f"/api/v1/tareas/{task['id']}/documentos",
            headers=headers,
            files={"file": file_data2},
        )
        assert response.status_code == 400
        assert "demasiado grande" in response.json()["detail"]

    # Tests para reindexado RAG de un adjunto
    ENQUEUE_TARGET = (
        "app.services.rag_service.rag_service.enqueue_attachment_text_indexing"
    )
    RUN_REINDEX_TARGET = "app.services.rag_service.rag_service.run_reindex"

    def upload_project_document(self, headers, project_id, filename="reindex.pdf"):
        """Sube un documento sin disparar el indexado real."""
        with patch(self.ENQUEUE_TARGET, return_value=False):
            response = client.post(
                f"/api/v1/proyectos/{project_id}/documentos",
                headers=headers,
                files={"file": self.create_test_pdf_file(filename)},
            )
        assert response.status_code == 201
        return response.json()

    def test_reindex_document_returns_202_and_sets_pending(self):
        """El dueño obtiene 202, el estado queda pending y se agenda el trabajo"""
        headers, _ = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        attachment = self.upload_project_document(headers, project["id"])

        with TestingSessionLocal() as db:
            stored = db.get(Attachment, attachment["id"])
            assert stored is not None
            stored.indexing_status = "indexed"
            db.commit()

        with patch(self.RUN_REINDEX_TARGET) as run_reindex:
            response = client.post(
                f"/api/v1/documentos/{attachment['id']}/reindex", headers=headers
            )

        assert response.status_code == 202
        assert response.json() == {
            "attachment_id": attachment["id"],
            "status": "queued",
        }
        run_reindex.assert_called_once_with([attachment["id"]])

        with TestingSessionLocal() as db:
            stored = db.get(Attachment, attachment["id"])
            assert stored is not None
            assert stored.indexing_status == "pending"

    def test_reindex_document_missing_returns_404(self):
        """Un id inexistente devuelve 404 y no agenda trabajo"""
        headers, _ = self.create_test_user_and_login()

        with patch(self.RUN_REINDEX_TARGET) as run_reindex:
            response = client.post("/api/v1/documentos/999999/reindex", headers=headers)

        assert response.status_code == 404
        run_reindex.assert_not_called()

    def test_reindex_document_foreign_owner_returns_403(self):
        """Un usuario ajeno no puede reindexar el documento"""
        headers1, _ = self.create_test_user_and_login("reindex_owner@example.com")
        project = self.create_test_project(headers1)
        attachment = self.upload_project_document(headers1, project["id"], "owner.pdf")

        headers2, _ = self.create_test_user_and_login("reindex_other@example.com")

        with patch(self.RUN_REINDEX_TARGET) as run_reindex:
            response = client.post(
                f"/api/v1/documentos/{attachment['id']}/reindex", headers=headers2
            )

        assert response.status_code == 403
        run_reindex.assert_not_called()

    def test_reindex_upload_restores_missing_file_and_sets_pending(self):
        """El dueño re-sube el archivo y recupera un adjunto cuyo archivo faltaba"""
        headers, _ = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        attachment = self.upload_project_document(headers, project["id"], "missing.pdf")

        with TestingSessionLocal() as db:
            stored = db.get(Attachment, attachment["id"])
            assert stored is not None
            file_path = Path(str(stored.file_path))

        try:
            file_path.unlink(missing_ok=True)
            assert not file_path.exists()

            restored_content = b"restored pdf content"
            with patch(self.RUN_REINDEX_TARGET) as run_reindex:
                response = client.post(
                    f"/api/v1/documentos/{attachment['id']}/reindex/upload",
                    headers=headers,
                    files={
                        "file": (
                            "restored.pdf",
                            io.BytesIO(restored_content),
                            "application/pdf",
                        )
                    },
                )

            assert response.status_code == 202
            assert response.json() == {
                "attachment_id": attachment["id"],
                "status": "queued",
            }
            run_reindex.assert_called_once_with([attachment["id"]])
            assert file_path.read_bytes() == restored_content

            with TestingSessionLocal() as db:
                stored = db.get(Attachment, attachment["id"])
                assert stored is not None
                assert stored.indexing_status == "pending"
                assert stored.file_name == "restored.pdf"
                assert stored.file_size == len(restored_content)
                assert stored.file_path == str(file_path)
        finally:
            file_path.unlink(missing_ok=True)

    def test_reindex_upload_missing_attachment_returns_404(self):
        """Un id inexistente devuelve 404 y no agenda trabajo"""
        headers, _ = self.create_test_user_and_login()

        with patch(self.RUN_REINDEX_TARGET) as run_reindex:
            response = client.post(
                "/api/v1/documentos/999999/reindex/upload",
                headers=headers,
                files={"file": self.create_test_pdf_file("missing.pdf")},
            )

        assert response.status_code == 404
        run_reindex.assert_not_called()

    def test_reindex_upload_foreign_owner_returns_403(self):
        """Un usuario ajeno no puede restaurar el archivo del documento"""
        headers1, _ = self.create_test_user_and_login("upload_owner@example.com")
        project = self.create_test_project(headers1)
        attachment = self.upload_project_document(headers1, project["id"], "owned.pdf")

        with TestingSessionLocal() as db:
            stored = db.get(Attachment, attachment["id"])
            assert stored is not None
            file_path = Path(str(stored.file_path))

        headers2, _ = self.create_test_user_and_login("upload_other@example.com")

        try:
            file_path.unlink(missing_ok=True)
            with patch(self.RUN_REINDEX_TARGET) as run_reindex:
                response = client.post(
                    f"/api/v1/documentos/{attachment['id']}/reindex/upload",
                    headers=headers2,
                    files={"file": self.create_test_pdf_file("intruder.pdf")},
                )

            assert response.status_code == 403
            run_reindex.assert_not_called()
            assert not file_path.exists()
        finally:
            file_path.unlink(missing_ok=True)

    def test_reindex_upload_invalid_type_returns_400(self):
        """Un archivo con tipo no permitido devuelve 400 y no se guarda"""
        headers, _ = self.create_test_user_and_login()
        project = self.create_test_project(headers)
        attachment = self.upload_project_document(headers, project["id"], "valid.pdf")

        with TestingSessionLocal() as db:
            stored = db.get(Attachment, attachment["id"])
            assert stored is not None
            file_path = Path(str(stored.file_path))

        try:
            file_path.unlink(missing_ok=True)
            with patch(self.RUN_REINDEX_TARGET) as run_reindex:
                response = client.post(
                    f"/api/v1/documentos/{attachment['id']}/reindex/upload",
                    headers=headers,
                    files={"file": self.create_test_invalid_file("restore.txt")},
                )

            assert response.status_code == 400
            assert "Tipo de archivo no permitido" in response.json()["detail"]
            run_reindex.assert_not_called()
            assert not file_path.exists()
        finally:
            file_path.unlink(missing_ok=True)


class TestReindexUploadThreadpool:
    """POST /documentos/{id}/reindex/upload offloads sync work sequentially"""

    def create_test_user_and_login(self, email="tp@example.com"):
        user_data = {
            "email": email,
            "full_name": "Test User",
            "password": "Test123456",
            "phone_number": "+573001239999",
        }
        register_response = client.post("/api/v1/auth/register", json=user_data)
        assert register_response.status_code == 201
        login_response = client.post(
            "/api/v1/auth/login", data={"username": email, "password": "Test123456"}
        )
        assert login_response.status_code == 200
        token = login_response.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def test_reindex_upload_runs_threadpool_calls_sequentially_on_one_session(self):
        headers = self.create_test_user_and_login()
        calls: list[tuple[str, tuple, dict]] = []

        async def fake_run_in_threadpool(func, *args, **kwargs):
            calls.append((func.__name__, args, kwargs))
            if func.__name__ == "authorize_attachment_reindex":
                return SimpleNamespace(id=123)
            return None

        with patch(
            "app.api.api_v1.documentos.run_in_threadpool",
            new=fake_run_in_threadpool,
        ):
            with patch("app.services.rag_service.rag_service.run_reindex"):
                response = client.post(
                    "/api/v1/documentos/123/reindex/upload",
                    headers=headers,
                    files={
                        "file": ("doc.pdf", io.BytesIO(b"content"), "application/pdf")
                    },
                )

        assert response.status_code == 202
        assert response.json() == {"attachment_id": 123, "status": "queued"}

        assert len(calls) == 2
        first_name, first_args, first_kwargs = calls[0]
        second_name, second_args, second_kwargs = calls[1]

        assert first_name == "authorize_attachment_reindex"
        assert first_kwargs["mark_pending"] is False
        assert first_kwargs["attachment_id"] == 123

        assert second_name == "replace_attachment_file"
        # Sequential: authorize completes before replace starts
        assert first_args[0] is second_args[0]  # same DB session, one thread at a time


def test_reindex_upload_response_schema():
    from app.schemas.reindex import ReindexUploadResponse

    schema = ReindexUploadResponse(attachment_id=5, status="queued")
    assert schema.model_dump() == {"attachment_id": 5, "status": "queued"}
    assert set(ReindexUploadResponse.model_fields) == {"attachment_id", "status"}
    assert ReindexUploadResponse.model_fields["attachment_id"].annotation is int
    assert ReindexUploadResponse.model_fields["status"].annotation is str
