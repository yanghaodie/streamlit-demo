# -*- coding: utf-8 -*-
"""合同文件文本提取：支持 docx（含表格内容）与 pdf（文字层）。"""
import io
import zipfile
import xml.etree.ElementTree as ET

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MIN_VALID_CHARS = 30  # 低于该字符数视为提取失败


def extract_text(file_bytes: bytes, filename: str) -> str:
    """按文件扩展名分发解析，返回全文文本。"""
    name = (filename or "").lower()
    if name.endswith(".docx"):
        return _extract_docx(file_bytes)
    if name.endswith(".pdf"):
        return _extract_pdf(file_bytes)
    raise ValueError("仅支持 .docx 与 .pdf 格式的合同文件")


def _extract_docx(file_bytes: bytes) -> str:
    """解析 docx：解压读取 word/document.xml，按段落拼接 w:t 文本。

    表格单元格内的段落同样会被遍历到，顺序与文档一致。
    """
    try:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            xml_bytes = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as e:
        raise ValueError("docx 文件损坏或不是标准 Word 文档") from e

    root = ET.fromstring(xml_bytes)
    lines = []
    for para in root.iter(f"{W_NS}p"):
        text = "".join(t.text or "" for t in para.iter(f"{W_NS}t")).strip()
        if text:
            lines.append(text)

    text = "\n".join(lines)
    if len(text.strip()) < MIN_VALID_CHARS:
        raise ValueError("未能从 docx 中提取到有效文本（疑似图片型文档）")
    return text


def _extract_pdf(file_bytes: bytes) -> str:
    """解析 pdf 文字层；无文字层（扫描件）时明确报错。"""
    try:
        from pypdf import PdfReader
    except ImportError as e:
        raise ValueError("缺少 pypdf 依赖，请先安装：pip install pypdf") from e

    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception:
                raise ValueError("PDF 已加密，无法解析，请提供未加密版本")
        pages = [page.extract_text() or "" for page in reader.pages]
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"PDF 解析失败：{e}") from e

    text = "\n".join(pages).strip()
    if len(text) < MIN_VALID_CHARS:
        raise ValueError("PDF 无文字层（疑似扫描件/图片合同），请上传 Word 版或含文字层的 PDF")
    return text
