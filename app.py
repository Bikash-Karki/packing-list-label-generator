import re, json, zipfile, tempfile
from pathlib import Path
import streamlit as st
import pandas as pd
from PIL import Image

st.set_page_config(page_title="Packing List Tool", layout="wide")
st.title("📦 Packing List Extractor")
st.write("Upload packing list → get JSON + A5 PDF labels")

def clean_color(value):
    value = str(value).upper()
    value = re.sub(r"\bCOL\b|\bCOLOR\b|\bCOLOUR\b|\bBOX\b", " ", value)
    value = re.split(r"\s+\d+", value)[0]
    value = re.sub(r"[^A-Z\s\-]", " ", value)
    return re.sub(r"\s+", " ", value).strip()

def ocr_image(img):
    import pytesseract, cv2, numpy as np
    img_np = np.array(img.convert("RGB"))
    gray = cv2.cvtColor(img_np, cv2.COLOR_RGB2GRAY)
    gray = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY)[1]
    return pytesseract.image_to_string(gray)

def extract_text(path):
    ext = path.split(".")[-1].lower()

    if ext in ["jpg", "jpeg", "png"]:
        return [ocr_image(Image.open(path))]

    if ext == "pdf":
        import pdfplumber
        pages = []
        with pdfplumber.open(path) as pdf:
            for p in pdf.pages:
                pages.append(p.extract_text() or "")

        if sum(len(p.strip()) for p in pages) < 100:
            import fitz
            pages = []
            doc = fitz.open(path)
            for page in doc:
                pix = page.get_pixmap(dpi=300)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                pages.append(ocr_image(img))

        return pages

    raise ValueError("Only PDF/image supported in this version")

def extract_header(text):
    pre = re.search(r"(PO\s*NO|ORDER\s*NO|PRE\s*ADV\s*ID|PRE\s*ADVICE)[:\s\-]*([0-9]+)", text, re.I)
    style = re.search(r"(STYLE\s*NO|ARTICLE\s*NO|ITEM\s*NO|PART\s*NO)[:\s\-]*([A-Z0-9\-]+)", text, re.I)
    name = re.search(r"(STYLE\s*NAME|ARTICLE\s*NAME|DESCRIPTION|NAME)[:\s\-]*([A-Z0-9\-\s]+)", text, re.I)

    name_val = ""
    if name:
        name_val = re.split(r"\n|DESTINATION|CARTON|ORDER|STYLE|ARTICLE", name.group(2), flags=re.I)[0].strip()

    return {
        "Pre Adv Id": pre.group(2) if pre else "",
        "Name": name_val,
        "Style No.": style.group(2) if style else ""
    }

def parse_line(line):
    line = line.replace("—", "-").replace("–", "-").strip()
    line = re.sub(r"[ \t]+", " ", line)

    # Example: 1 - 5 5 12A-1 COL COFFEE BEAN ...
    m = re.match(r"^(\d+)\s*-\s*(\d+)\s+(\d+)\s+(.+)$", line, re.I)
    if m:
        start, end, qty = int(m.group(1)), int(m.group(2)), int(m.group(3))
        rest = m.group(4).split()

        if rest and re.fullmatch(r"[A-Z0-9\-]+", rest[0], re.I):
            rest = rest[1:]
        if rest and rest[0].upper() in ["COL", "COLOR", "COLOUR"]:
            rest = rest[1:]

        return {
            "Carton Range": f"{start}-{end}",
            "Total": qty,
            "Color": clean_color(" ".join(rest))
        }

    # Example: 1/5 COFFEE BEAN
    m = re.match(r"^(\d+)\s*/\s*(\d+)\s+(.+)$", line, re.I)
    if m:
        start, end = int(m.group(1)), int(m.group(2))
        return {
            "Carton Range": f"{start}-{end}",
            "Total": end,
            "Color": clean_color(m.group(3))
        }

    return None

def create_a5_pdf(output, pdf_path):
    from reportlab.lib.pagesizes import A5
    from reportlab.pdfgen import canvas

    c = canvas.Canvas(str(pdf_path), pagesize=A5)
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

def process(uploaded_file):
    with tempfile.TemporaryDirectory() as temp:
        temp = Path(temp)
        file_path = temp / uploaded_file.name

        with open(file_path, "wb") as f:
            f.write(uploaded_file.getbuffer())

        pages = extract_text(str(file_path))
        all_text = "\n".join(pages)

        header = extract_header(all_text)
        cartons = []

        for page in pages:
            for line in page.splitlines():
                parsed = parse_line(line)
                if parsed and parsed["Color"]:
                    cartons.append(parsed)

        output = {
            "Pre Adv Id": header["Pre Adv Id"],
            "Name": header["Name"],
            "Style No.": header["Style No."],
            "Cartons": cartons
        }

        json_path = temp / "output.json"
        pdf_path = temp / "A5_labels.pdf"
        zip_path = temp / "packing_output.zip"

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(output, f, indent=2, ensure_ascii=False)

        create_a5_pdf(output, pdf_path)

        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(json_path, "output.json")
            z.write(pdf_path, "A5_labels.pdf")

        with open(zip_path, "rb") as f:
            zip_data = f.read()

        return output, zip_data

file = st.file_uploader("Upload packing list", type=["pdf", "jpg", "jpeg", "png"])

if file:
    if st.button("Run Extraction", type="primary"):
        with st.spinner("Processing..."):
            output, zip_data = process(file)

        st.success("Done")

        st.metric("Label groups", len(output["Cartons"]))
        st.json(output)

        st.download_button(
            "Download ZIP with JSON + A5 PDF Labels",
            zip_data,
            file_name="packing_output.zip",
            mime="application/zip"
        )
