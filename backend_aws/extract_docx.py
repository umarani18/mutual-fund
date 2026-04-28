from docx import Document

doc = Document(r'd:\Neurostack\Finchat\Hardcode_ MF Logic.docx')

with open(r'd:\Neurostack\Finchat\backend_aws\docx_content.txt', 'w', encoding='utf-8') as f:
    f.write("=== FULL PARAGRAPHS ===\n\n")
    for i, p in enumerate(doc.paragraphs):
        if p.text.strip():
            f.write(f"{p.text}\n")
    
    f.write("\n\n=== TABLES ===\n\n")
    for ti, table in enumerate(doc.tables):
        f.write(f"\n--- Table {ti} ---\n")
        for ri, row in enumerate(table.rows):
            cells = [c.text.strip() for c in row.cells]
            f.write(f"  {' | '.join(cells)}\n")

print("Extracted to docx_content.txt")
