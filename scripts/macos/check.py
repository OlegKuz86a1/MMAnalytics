"""Check the development server and offline document processing on disposable data."""
import io
import os
import zipfile
import json
from urllib.request import ProxyHandler, Request, build_opener

client = build_opener(ProxyHandler({}))
base = "http://127.0.0.1:15178"
projects = base + "/api/v1/pitchdeck/projects"


def get(path):
    with client.open(path, timeout=12) as result:
        return json.load(result)


def preview():
    # Build a small XML-based test document in memory without an office suite.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", (
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>'
        ))
        archive.writestr("_rels/.rels", (
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '</Relationships>'
        ))
        archive.writestr("word/document.xml", (
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>Пример для проверки чтения документов. Код MMA-CD-218.</w:t>'
            '</w:r></w:p></w:body></w:document>'
        ))
    boundary = os.urandom(14).hex()
    payload = (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="example.docx"\r\n'
               'Content-Type: application/vnd.openxmlformats-officedocument.wordprocessingml.document\r\n\r\n').encode()
    payload += buffer.getvalue() + f"\r\n--{boundary}--\r\n".encode()
    return get(Request(projects + "/preview", data=payload, headers={
        "Content-Type": "multipart/form-data; boundary=" + boundary
    }))


if __name__ == "__main__":
    assert get(base + "/health")["service"] == "osint-agent"
    assert get(projects + "/settings")["methodology"]
    assert "MMA-CD-218" in str(preview())
    print("Сервер отвечает. Интерфейс передаёт запросы. Текст тестового документа прочитан.")
