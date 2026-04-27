import os
import re
import json
import zipfile
import tempfile
from pathlib import Path

import streamlit as st
import pandas as pd
from PIL import Image

# -----------------------------
# UI
# -----------------------------
st.set_page_config(page_title="Packing List Tool", layout="wide")

st.title("📦 Packing List Extractor")
st.write("Upload PDF / Excel / Image → Get JSON + A5 Labels")

# -----------------------------
# HELPERS
# -----------------------------
def normalize_line(line):
    line = line.replace("—", "-").replace("–", "-")
    line = re.sub(r"[ \t]+", " ", line)
    return line.strip()

def clean_color(value):
    value = str(value).upper()
    value = re.sub(r"\bCOL\b|\bCOLOR\b|\bCOLOUR\b", " ", value)
    value = re.split(r"\s+\d+", value)[0]
    value = re.sub(r"[^A-Z\s\-]", " ", value)
    return re.sub(r"\s+", " ", value).strip()

# -----------------------------
# OCR
# -----------------------------
def ocr_image(img):
    import pytesseract
    import cv2
    import numpy as np

    img_np = np.array(img.convert("RGB"))
    gray = cv2.cvtColor(img_np, cv2.COLOR_RGB2GRAY)
    gray = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)[1]
    return pytesseract.image_to_string(gray)

# -----------------------------
# TEXT EXTRACTION
# -----------------------------
def extract_text(file_path):
    ext = file_path.split(".")[-1].lower()

    if ext in ["jpg", "jpeg", "png"]:
        return [ocr_image(Image.open(file_path))]

    elif ext == "pdf":
        pages = []
        import pdfplumber

        with pdfplumber.open(file_path) as pdf:
            for p in pdf.pages:
                pages.append(p.extract_text() or "")

        # fallback OCR
        if sum(len(p) for p in pages) < 100:
            import fitz
            pages = []
            doc = fitz.open(file_path)

            for page in doc:
                pix = page.get_pixmap(dpi=300)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                pages.append(ocr_image(img))

        return pages

    elif ext in ["xlsx", "xls"]:
        return pd.read_excel(file_path)

    else:
        raise ValueError("Unsupported file")

# -----------------------------
# HEADER
# -----------------------------
def extract_header(text):
    id_match = re.search(r"(ORDER|PO).*?(\d+)", text, re.I)
    style_match = re.search(r"(STYLE|ARTICLE).*?([A-Z0-9\-]+)", text, re.I)
    name_match = re.search(r"(NAME|DESCRIPTION).*?([A-Z0-9\-\s]+)", text, re.I)

    return {
        "Pre Adv Id": id_match.group(2) if id_match else "",
        "Name": name_match.group(2).strip() if name_match else "",
        "Style No.": style_match.group(2) if style_match else ""
    }

# -----------------------------
# CARTON PARSER
# -----------------------------
def parse_line(line):
    line = normalize_line(line)

    # 1 - 5 format
    m = re.match(r"(\d+)\s*-\s*(\d+)\s+(\d+)\s+(.+)", line)
    if m:
        start, end, qty = int(m.group(1)), int(m.group(2)), int(m.group(3))
        color = clean_color(m.group(4))
        return {"Carton Range": f"{start}-{end}", "Total": qty, "Color": color}

    # 1/5 format
    m = re.match(r"(\d+)\s*/\s*(\d+)\s+(.+)", line)
    if m:
        start, end = int(m.group(1)), int(m.group(2))
        return {
            "Carton Range": f"{start}-{end}",
            "Total": end,
            "Color": clean_color(m.group(3))
        }

    return None

# -----------------------------
# PROCESS
# -----------------------------
def process(uploaded_file):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / uploaded_file.name
        with open(path, "wb") as f:
            f.write(uploaded_file.getbuffer())

        data = extract_text(str(path))

        if isinstance(data, pd.DataFrame):
            st.error("Excel parsing simplified here (can extend later)")
            return None, None

        text = "\n".join(data)
        header = extract_header(text)

        cartons = []
        for page in data:
            for line in page.split("\n"):
                c = parse_line(line)
                if c:
                    cartons.append(c)

        output = {
            "Pre Adv Id": header["Pre Adv Id"],
            "Name": header["Name"],
            "Style No.": header["Style No."],
            "Cartons": cartons
        }

        zip_path = Path(temp) / "output.zip"

        with zipfile.ZipFile(zip_path, "w") as z:
            json_path = Path(temp) / "output.json"
            with open(json_path, "w") as f:
                json.dump(output, f, indent=2)

            z.write(json_path, "output.json")

        return output, open(zip_path, "rb").read()

# -----------------------------
# UI FLOW
# -----------------------------
file = st.file_uploader("Upload file", type=["pdf","xlsx","xls","jpg","png","jpeg"])

if file:
    if st.button("Run"):
        with st.spinner("Processing..."):
            result, zip_data = process(file)

        if result:
            st.success("Done")
            st.json(result)

            st.download_button(
                "Download ZIP",
                zip_data,
                "packing_output.zip"
            )