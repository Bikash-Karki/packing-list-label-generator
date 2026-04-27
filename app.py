# FINAL SMART PACKING LIST EXTRACTOR - STREAMLIT VERSION
# Upload PDF / Image / Excel → Extract → JSON + A5 PDF labels per Pre Adv Id → ZIP download
# 1 label per carton range

import os
import re
import json
import zipfile
import tempfile
from pathlib import Path

import streamlit as st
import pandas as pd
from PIL import Image

# ---------- STREAMLIT UI ----------
st.set_page_config(page_title="Packing List Extractor", page_icon="📦", layout="wide")

st.title("📦 Packing List Extractor")
st.write("Upload PDF / Image / Excel → Extract JSON + A5 PDF labels per Pre Adv Id")

uploaded_file = st.file_uploader(
    "Upload packing list",
    type=["xlsx", "xls", "pdf", "jpg", "jpeg", "png"]
)

# ---------- NORMALIZATION ----------
def normalize_text_keep_lines(text):
    text = text.replace("—", "-").replace("–", "-").replace("−", "-")
    text = text.replace("：", ":")
    text = re.sub(r"[ \t]+", " ", text)
    return text

def normalize_line(line):
    line = line.replace("—", "-").replace("–", "-").replace("−", "-")
    line = line.replace("：", ":")
    line = re.sub(r"[ \t]+", " ", line)
    return line.strip()

def clean_color(value):
    value = str(value).upper()

    value = re.sub(
        r"\bCOL\b|\bCOLOR\b|\bCOLOUR\b|\bBOX\b|\bASSORTMENT\b|\bASSORTM\b|\bRATIO\b",
        " ",
        value
    )

    value = re.split(r"\s+\d+(\.\d+)?\b", value)[0]
    value = re.sub(r"[^A-Z\s\-]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()

    return value

def safe_name(value):
    value = str(value).strip()
    value = re.sub(r"[^A-Za-z0-9_-]", "_", value)
    return value or "UNKNOWN"

# ---------- ALIASES ----------
ID_ALIAS = r"(PO\s*NO\.?|PO\.?\s*/?\s*NO\.?|PONO|P\.O\.?\s*NO\.?|O\s*/\s*NO\.?|O\s*NO\.?|ORDER\s*NO\.?|ORDER\s*NUMBER|PRE\s*ADV\s*ID|PRE\s*ADVICE)"
STYLE_ALIAS = r"(STYLE\s*NO\.?|STYLE\s*NUMBER|STYLE\s*NUM|ARTICLE\s*NO\.?|ARTICLE\s*NUMBER|ARTICLE\s*NUM|ITEM\s*NO\.?|ITEM\s*NUMBER|ITEM\s*NUM|PART\s*NO\.?|PART\s*NUMBER|PART\s*NUM)"
NAME_ALIAS = r"(STYLE\s*NAME|ARTICLE\s*NAME|PART\s*NAME|ITEM\s*NAME|PRODUCT\s*NAME|DESCRIPTION|NAME)"

# ---------- OCR ----------
def ocr_image(img):
    import pytesseract
    import cv2
    import numpy as np

    img_np = np.array(img.convert("RGB"))
    gray = cv2.cvtColor(img_np, cv2.COLOR_RGB2GRAY)
    gray = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)[1]
    return pytesseract.image_to_string(gray)

# ---------- EXTRACT TEXT PAGE BY PAGE ----------
def extract_text_pages(path):
    ext = path.lower().split(".")[-1]
    pages = []

    if ext in ["jpg", "jpeg", "png"]:
        text = ocr_image(Image.open(path))
        pages.append(normalize_text_keep_lines(text))

    elif ext == "pdf":
        try:
            import pdfplumber
            with pdfplumber.open(path) as pdf:
                for page in pdf.pages:
                    text = page.extract_text() or ""
                    pages.append(normalize_text_keep_lines(text))
        except Exception:
            pages = []

        if sum(len(p.strip()) for p in pages) < 100:
            import fitz
            pages = []
            doc = fitz.open(path)

            for page in doc:
                pix = page.get_pixmap(dpi=300)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                text = ocr_image(img)
                pages.append(normalize_text_keep_lines(text))

    elif ext in ["xlsx", "xls"]:
        return pd.read_excel(path)

    else:
        raise ValueError("Unsupported file type")

    return pages

# ---------- HEADER EXTRACTION ----------
def extract_header(all_text):
    id_match = re.search(
        rf"{ID_ALIAS}\s*[:\-]?\s*([0-9]+)",
        all_text,
        re.I
    )

    style_match = re.search(
        rf"{STYLE_ALIAS}\s*[:\-]?\s*([A-Z0-9\-]+)",
        all_text,
        re.I
    )

    name_match = re.search(
        rf"{NAME_ALIAS}\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-\s/]+)",
        all_text,
        re.I
    )

    name_val = ""
    if name_match:
        name_val = re.split(
            rf"\n|{ID_ALIAS}|{STYLE_ALIAS}|CARTON|DESTINATION|ORDER\s*QTY|SHIPMENT\s*QTY|SHIPPED\s*QTY",
            name_match.group(2),
            flags=re.I
        )[0].strip()

    return {
        "Pre Adv Id": id_match.group(2) if id_match else "",
        "Name": name_val,
        "Style No.": style_match.group(2) if style_match else ""
    }

def detect_page_id(page_text):
    m = re.search(
        rf"{ID_ALIAS}\s*[:\-]?\s*([0-9]+)",
        page_text,
        re.I
    )
    return m.group(2) if m else None

# ---------- SMART CARTON PARSER ----------
def parse_carton_line(line):
    line = normalize_line(line)

    # Skip obvious header lines unless they contain an actual carton range
    if re.search(r"CTN|CARTON|QTY|COLOR|COLOUR|TOTAL|WEIGHT|MEASUREMENT", line, re.I):
        if not re.search(r"\d+\s*[-/]\s*\d+", line):
            return None

    # CASE 1: range with dash
    # 1 - 5 5 12A-1 COL COFFEE BEAN 2 3 3
    # 238 - 242 10000 12A-1-N COFFEE BEAN 2 3
    # 671 - 671 1 WEHKAMP TRUE RED 11 4
    m = re.match(r"^(\d+)\s*-\s*(\d+)\s+(.+)$", line, re.I)

    if m:
        start = int(m.group(1))
        end = int(m.group(2))
        rest = m.group(3).strip()

        tokens = rest.split()
        total = (end - start) + 1

        # First token after range can be CTN QTY
        if tokens and tokens[0].isdigit():
            possible_qty = int(tokens[0])
            if possible_qty > 0:
                total = possible_qty
                tokens = tokens[1:]

        # Remove line number / internal PO-like token
        if tokens and re.fullmatch(r"\d{4,}", tokens[0]):
            tokens = tokens[1:]

        # Remove box / assortment token
        if tokens and re.fullmatch(r"[A-Z0-9]+[-A-Z0-9]*", tokens[0], re.I):
            tokens = tokens[1:]

        # Remove COL / COLOR / COLOUR
        if tokens and tokens[0].upper() in ["COL", "COLOR", "COLOUR"]:
            tokens = tokens[1:]

        color = clean_color(" ".join(tokens))

        if color:
            return {
                "Carton Range": f"{start}-{end}",
                "Total": total,
                "Color": color
            }

    # CASE 2: range with slash
    # 1/5 COFFEE BEAN means carton range 1-5, total 5
    m = re.match(r"^(\d+)\s*/\s*(\d+)\s+(.+)$", line, re.I)

    if m:
        start = int(m.group(1))
        end = int(m.group(2))
        color = clean_color(m.group(3))

        if color:
            return {
                "Carton Range": f"{start}-{end}",
                "Total": end,
                "Color": color
            }

    # CASE 3: separate from/to/qty without dash
    # 1 5 5 12A-1 COL COFFEE BEAN 2 3 3
    m = re.match(r"^(\d+)\s+(\d+)\s+(\d+)\s+(.+)$", line, re.I)

    if m:
        start = int(m.group(1))
        end = int(m.group(2))
        total = int(m.group(3))
        tokens = m.group(4).split()

        # Remove box / assortment
        if tokens and re.fullmatch(r"[A-Z0-9]+[-A-Z0-9]*", tokens[0], re.I):
            tokens = tokens[1:]

        if tokens and tokens[0].upper() in ["COL", "COLOR", "COLOUR"]:
            tokens = tokens[1:]

        color = clean_color(" ".join(tokens))

        if color:
            return {
                "Carton Range": f"{start}-{end}",
                "Total": total,
                "Color": color
            }

    return None

def extract_cartons_by_page_id(pages):
    current_id = "UNKNOWN"
    grouped = {}

    for page_index, page_text in enumerate(pages, start=1):
        found_id = detect_page_id(page_text)

        if found_id:
            current_id = found_id

        if current_id not in grouped:
            grouped[current_id] = []

        lines = [normalize_line(l) for l in page_text.splitlines() if normalize_line(l)]

        for line in lines:
            carton = parse_carton_line(line)

            if carton:
                grouped[current_id].append(carton)

    return grouped

# ---------- EXCEL PARSING ----------
def extract_excel_by_id(df):
    df = df.dropna(how="all")
    df.columns = [str(c).lower().strip() for c in df.columns]

    def find_col(keys):
        for c in df.columns:
            c_clean = re.sub(r"[^a-z0-9 ]", " ", c.lower())
            if any(k in c_clean for k in keys):
                return c
        return None

    id_col = find_col([
        "po no", "po", "p o no", "pono", "o no", "order no", "order number",
        "pre adv", "pre advice"
    ])
    style_col = find_col([
        "style no", "style number", "article no", "article number",
        "item no", "item number", "part no", "part number"
    ])
    name_col = find_col([
        "style name", "article name", "part name", "item name",
        "product name", "description", "name"
    ])
    c_range = find_col([
        "carton number", "carton no", "ctn no", "box no",
        "carton range", "ctn range", "carton", "ctn", "box"
    ])
    c_from = find_col(["ctn from", "carton from", "from"])
    c_to = find_col(["ctn to", "carton to", "to"])
    c_qty = find_col([
        "ctn qty", "carton qty", "box qty", "qty", "quantity",
        "no of carton", "no of cartons", "total carton", "total ctn", "cartons"
    ])
    c_color = find_col([
        "color", "colour", "col", "colorway", "colourway"
    ])

    grouped = {}
    current_id = "UNKNOWN"

    header = {
        "Pre Adv Id": "",
        "Name": "",
        "Style No.": ""
    }

    if id_col and df[id_col].dropna().shape[0] > 0:
        header["Pre Adv Id"] = str(df[id_col].dropna().iloc[0]).strip()
    if name_col and df[name_col].dropna().shape[0] > 0:
        header["Name"] = str(df[name_col].dropna().iloc[0]).strip()
    if style_col and df[style_col].dropna().shape[0] > 0:
        header["Style No."] = str(df[style_col].dropna().iloc[0]).strip()

    for _, r in df.iterrows():
        if id_col and not pd.isna(r.get(id_col)):
            current_id = str(r[id_col]).strip()

        start = None
        end = None

        if c_from and c_to and not pd.isna(r.get(c_from)) and not pd.isna(r.get(c_to)):
            start = int(float(r[c_from]))
            end = int(float(r[c_to]))

        elif c_range and not pd.isna(r.get(c_range)):
            val = str(r[c_range]).replace("—", "-").replace("–", "-").replace("−", "-")

            m = re.search(r"(\d+)\s*-\s*(\d+)", val)
            if m:
                start = int(m.group(1))
                end = int(m.group(2))
            else:
                m = re.search(r"(\d+)\s*/\s*(\d+)", val)
                if m:
                    start = int(m.group(1))
                    end = int(m.group(2))
                else:
                    n = re.search(r"\d+", val)
                    if n:
                        start = end = int(n.group(0))

        if start is None or end is None:
            continue

        total = (end - start) + 1

        if c_qty and not pd.isna(r.get(c_qty)):
            try:
                total = int(float(r[c_qty]))
            except Exception:
                total = (end - start) + 1

        color = clean_color(str(r[c_color])) if c_color and not pd.isna(r.get(c_color)) else ""

        if current_id not in grouped:
            grouped[current_id] = []

        grouped[current_id].append({
            "Carton Range": f"{start}-{end}",
            "Total": total,
            "Color": color
        })

    return header, grouped

# ---------- PDF LABEL CREATION ----------
def create_pdf(output, pdf_file):
    from reportlab.lib.pagesizes import A5
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(pdf_file, pagesize=A5)
    w, h = A5

    for i, row in enumerate(output["Cartons"], start=1):
        c.setFont("Helvetica", 12)
        c.drawString(20, h - 35, f"Pre Adv Id: {output['Pre Adv Id']}")
        c.drawString(20, h - 55, f"Name: {output['Name']}")
        c.drawString(20, h - 75, f"Style No.: {output['Style No.']}")

        c.setFont("Helvetica-Bold", 32)
        c.drawString(20, h - 135, row["Carton Range"])

        c.setFont("Helvetica-Bold", 20)
        c.drawString(20, h - 175, f"Total: {row['Total']}")
        c.drawString(20, h - 210, f"Color: {row['Color']}")

        c.setFont("Helvetica", 10)
        c.drawRightString(w - 20, 20, f"{i}/{len(output['Cartons'])}")
        c.showPage()

    c.save()

# ---------- MAIN PROCESS ----------
def process_file(uploaded_file):
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_dir = Path(temp_dir)
        file_path = temp_dir / uploaded_file.name

        with open(file_path, "wb") as f:
            f.write(uploaded_file.getbuffer())

        data = extract_text_pages(str(file_path))

        if isinstance(data, pd.DataFrame):
            header, grouped_by_id = extract_excel_by_id(data)
        else:
            pages = data
            all_text = "\n".join(pages)

            st.subheader("Text preview")
            st.text("\n".join(all_text.splitlines()[:25]))

            header = extract_header(all_text)
            grouped_by_id = extract_cartons_by_page_id(pages)

        grouped_by_id = {
            pre_adv_id: cartons
            for pre_adv_id, cartons in grouped_by_id.items()
            if cartons
        }

        if not grouped_by_id:
            raise ValueError("No cartons found. Check OCR text or supplier format.")

        output_folder = temp_dir / "packing_list_outputs"
        output_folder.mkdir(exist_ok=True)

        generated_files = []
        master_output = {
            "Files": []
        }

        for pre_adv_id, cartons in grouped_by_id.items():
            final_id = pre_adv_id if pre_adv_id != "UNKNOWN" else header["Pre Adv Id"]

            output = {
                "Pre Adv Id": final_id,
                "Name": header["Name"],
                "Style No.": header["Style No."],
                "Cartons": cartons
            }

            safe_id = safe_name(final_id)

            json_file = output_folder / f"PreAdv_{safe_id}.json"
            pdf_file = output_folder / f"PreAdv_{safe_id}_labels.pdf"

            with open(json_file, "w", encoding="utf-8") as f:
                json.dump(output, f, indent=2, ensure_ascii=False)

            create_pdf(output, str(pdf_file))

            generated_files.extend([json_file, pdf_file])
            master_output["Files"].append(output)

        master_json = output_folder / "MASTER_ALL_PRE_ADV_IDS.json"

        with open(master_json, "w", encoding="utf-8") as f:
            json.dump(master_output, f, indent=2, ensure_ascii=False)

        generated_files.append(master_json)

        zip_file = temp_dir / "packing_list_outputs.zip"

        with zipfile.ZipFile(zip_file, "w", zipfile.ZIP_DEFLATED) as z:
            for file in generated_files:
                z.write(file, arcname=file.name)

        with open(zip_file, "rb") as f:
            zip_bytes = f.read()

        return master_output, zip_bytes

# ---------- STREAMLIT ACTION ----------
if uploaded_file:
    st.info(f"Selected file: {uploaded_file.name}")

    if st.button("Run Extraction", type="primary"):
        try:
            with st.spinner("Processing..."):
                master_output, zip_bytes = process_file(uploaded_file)

            st.success("Extraction completed")

            total_files = len(master_output["Files"])
            total_label_groups = sum(len(item["Cartons"]) for item in master_output["Files"])
            total_cartons = sum(
                carton["Total"]
                for item in master_output["Files"]
                for carton in item["Cartons"]
            )

            c1, c2, c3 = st.columns(3)
            c1.metric("Pre Adv Id files", total_files)
            c2.metric("Label groups", total_label_groups)
            c3.metric("Total cartons", total_cartons)

            st.subheader("JSON Preview")
            st.json(master_output)

            st.download_button(
                label="Download ZIP: JSON + PDF labels",
                data=zip_bytes,
                file_name="packing_list_outputs.zip",
                mime="application/zip"
            )

        except Exception as e:
            st.error("Extraction failed")
            st.exception(e)
else:
    st.warning("Upload a packing list to begin.")
