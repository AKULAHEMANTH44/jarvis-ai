/**
 * Phase 17 Pure-Node Document & Scaffold Generator.
 *
 * Produces genuinely valid binary PDF 1.4, OOXML ZIP archives (.docx, .xlsx, .pptx),
 * structured CSV, HTML, Markdown, TXT, and App Scaffold ZIP packages using built-in
 * Node `zlib` without requiring third-party runtime packages.
 */

import zlib from 'node:zlib';

export interface DocumentSectionInput {
  heading: string;
  paragraphs?: string[];
  bullets?: string[];
  table?: string[][];
}

export interface GeneratedDocumentResult {
  buffer: Buffer;
  filename: string;
  format: string;
  mimeType: string;
  engineUsed: string;
}

const MIME_BY_FORMAT: Record<string, string> = {
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  csv: 'text/csv; charset=utf-8',
  html: 'text/html; charset=utf-8',
  md: 'text/markdown; charset=utf-8',
  txt: 'text/plain; charset=utf-8',
  scaffold: 'application/zip'
};

function xmlEscape(val: string): string {
  return String(val)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}

function pdfEscape(val: string): string {
  return String(val)
    .replace(/[^\x20-\x7e]/g, '?')
    .replace(/\\/g, '\\\\')
    .replace(/\(/g, '\\(')
    .replace(/\)/g, '\\)');
}

function crc32(buf: Buffer): number {
  let crc = 0xffffffff;
  for (let i = 0; i < buf.length; i += 1) {
    crc ^= buf[i];
    for (let bit = 0; bit < 8; bit += 1) {
      crc = (crc & 1) !== 0 ? (crc >>> 1) ^ 0xedb88320 : crc >>> 1;
    }
  }
  return (crc ^ 0xffffffff) >>> 0;
}

function buildZipBuffer(entries: Array<{ name: string; data: Buffer | string }>): Buffer {
  const localParts: Buffer[] = [];
  const centralParts: Buffer[] = [];
  let offset = 0;

  for (const entry of entries) {
    const nameBuf = Buffer.from(entry.name, 'utf8');
    const rawData = typeof entry.data === 'string' ? Buffer.from(entry.data, 'utf8') : entry.data;
    const compressed = zlib.deflateRawSync(rawData);
    const sum = crc32(rawData);

    const localHeader = Buffer.alloc(30);
    localHeader.writeUInt32LE(0x04034b50, 0);
    localHeader.writeUInt16LE(20, 4);
    localHeader.writeUInt16LE(0, 6);
    localHeader.writeUInt16LE(8, 8);
    localHeader.writeUInt16LE(0, 10);
    localHeader.writeUInt16LE(0, 12);
    localHeader.writeUInt32LE(sum, 14);
    localHeader.writeUInt32LE(compressed.length, 18);
    localHeader.writeUInt32LE(rawData.length, 22);
    localHeader.writeUInt16LE(nameBuf.length, 26);
    localHeader.writeUInt16LE(0, 28);

    const localRecord = Buffer.concat([localHeader, nameBuf, compressed]);
    localParts.push(localRecord);

    const centralHeader = Buffer.alloc(46);
    centralHeader.writeUInt32LE(0x02014b50, 0);
    centralHeader.writeUInt16LE(20, 4);
    centralHeader.writeUInt16LE(20, 6);
    centralHeader.writeUInt16LE(0, 8);
    centralHeader.writeUInt16LE(8, 10);
    centralHeader.writeUInt16LE(0, 12);
    centralHeader.writeUInt16LE(0, 14);
    centralHeader.writeUInt32LE(sum, 16);
    centralHeader.writeUInt32LE(compressed.length, 20);
    centralHeader.writeUInt32LE(rawData.length, 24);
    centralHeader.writeUInt16LE(nameBuf.length, 28);
    centralHeader.writeUInt16LE(0, 30);
    centralHeader.writeUInt16LE(0, 32);
    centralHeader.writeUInt16LE(0, 34);
    centralHeader.writeUInt16LE(0, 36);
    centralHeader.writeUInt32LE(0, 38);
    centralHeader.writeUInt32LE(offset, 42);

    centralParts.push(Buffer.concat([centralHeader, nameBuf]));
    offset += localRecord.length;
  }

  const centralBlock = Buffer.concat(centralParts);
  const endRecord = Buffer.alloc(22);
  endRecord.writeUInt32LE(0x06054b50, 0);
  endRecord.writeUInt16LE(0, 4);
  endRecord.writeUInt16LE(0, 6);
  endRecord.writeUInt16LE(entries.length, 8);
  endRecord.writeUInt16LE(entries.length, 10);
  endRecord.writeUInt32LE(centralBlock.length, 12);
  endRecord.writeUInt32LE(offset, 16);
  endRecord.writeUInt16LE(0, 20);

  return Buffer.concat([...localParts, centralBlock, endRecord]);
}

function buildPdfBuffer(title: string, subtitle: string, author: string, sections: DocumentSectionInput[]): Buffer {
  const ops: string[] = [];
  let y = 735;
  const drawText = (txt: string, x: number, yPos: number, font: string, size: number) => {
    ops.push(`BT /${font} ${size} Tf 1 0 0 1 ${x} ${yPos} Tm (${pdfEscape(txt)}) Tj ET`);
  };

  drawText(title, 54, y, 'F2', 18);
  y -= 24;
  if (subtitle) {
    drawText(subtitle, 54, y, 'F1', 11);
    y -= 18;
  }
  drawText(`Author: ${author} | Generated: ${new Date().toISOString()}`, 54, y, 'F1', 9);
  y -= 22;

  for (const sec of sections) {
    if (y < 90) break;
    drawText(sec.heading, 54, y, 'F2', 13);
    y -= 18;
    for (const p of sec.paragraphs || []) {
      const wrapped = p.match(/.{1,82}(\s|$)/g) || [p];
      for (const line of wrapped) {
        if (y < 70) break;
        drawText(line.trim(), 54, y, 'F1', 10.5);
        y -= 14;
      }
      y -= 4;
    }
    for (const b of sec.bullets || []) {
      if (y < 70) break;
      drawText(`- ${b.slice(0, 82)}`, 64, y, 'F1', 10.5);
      y -= 14;
    }
    y -= 8;
  }

  const streamBody = Buffer.from(ops.join('\n') + '\n', 'latin1');
  const objects = [
    Buffer.from('<< /Type /Catalog /Pages 2 0 R >>', 'ascii'),
    Buffer.from('<< /Type /Pages /Kids [ 5 0 R ] /Count 1 >>', 'ascii'),
    Buffer.from('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>', 'ascii'),
    Buffer.from('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>', 'ascii'),
    Buffer.from('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents 6 0 R >>', 'ascii'),
    Buffer.concat([
      Buffer.from(`<< /Length ${streamBody.length} >>\nstream\n`, 'ascii'),
      streamBody,
      Buffer.from('endstream', 'ascii')
    ])
  ];

  const chunks: Buffer[] = [Buffer.from('%PDF-1.4\n', 'ascii')];
  const offsets: number[] = [0];
  let cursor = chunks[0].length;
  objects.forEach((obj, idx) => {
    offsets.push(cursor);
    const head = Buffer.from(`${idx + 1} 0 obj\n`, 'ascii');
    const tail = Buffer.from('\nendobj\n', 'ascii');
    chunks.push(head, obj, tail);
    cursor += head.length + obj.length + tail.length;
  });

  const xrefOffset = cursor;
  const xrefLines = [`xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`];
  for (let i = 1; i < offsets.length; i += 1) {
    xrefLines.push(`${String(offsets[i]).padStart(10, '0')} 00000 n \n`);
  }
  xrefLines.push(`trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`);
  chunks.push(Buffer.from(xrefLines.join(''), 'ascii'));
  return Buffer.concat(chunks);
}

function buildDocxBuffer(title: string, subtitle: string, sections: DocumentSectionInput[]): Buffer {
  const parts: string[] = [
    `<w:p><w:r><w:rPr><w:b/><w:sz w:val='32'/></w:rPr><w:t>${xmlEscape(title)}</w:t></w:r></w:p>`
  ];
  if (subtitle) {
    parts.push(`<w:p><w:r><w:t>${xmlEscape(subtitle)}</w:t></w:r></w:p>`);
  }
  for (const sec of sections) {
    parts.push(`<w:p><w:r><w:rPr><w:b/><w:sz w:val='24'/></w:rPr><w:t>${xmlEscape(sec.heading)}</w:t></w:r></w:p>`);
    for (const p of sec.paragraphs || []) {
      parts.push(`<w:p><w:r><w:t xml:space='preserve'>${xmlEscape(p)}</w:t></w:r></w:p>`);
    }
    for (const b of sec.bullets || []) {
      parts.push(`<w:p><w:r><w:t xml:space='preserve'>- ${xmlEscape(b)}</w:t></w:r></w:p>`);
    }
  }
  return buildZipBuffer([
    {
      name: '[Content_Types].xml',
      data: "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'><Default Extension='rels' ContentType='application/vnd.openxmlformats-package.relationships+xml'/><Default Extension='xml' ContentType='application/xml'/><Override PartName='/word/document.xml' ContentType='application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'/></Types>"
    },
    {
      name: '_rels/.rels',
      data: "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'><Relationship Id='rId1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument' Target='word/document.xml'/></Relationships>"
    },
    {
      name: 'word/document.xml',
      data: `<?xml version='1.0' encoding='UTF-8' standalone='yes'?><w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'><w:body>${parts.join('')}<w:sectPr/></w:body></w:document>`
    }
  ]);
}

function buildXlsxBuffer(title: string, subtitle: string, sections: DocumentSectionInput[]): Buffer {
  const rows: string[][] = [[title]];
  if (subtitle) rows.push([subtitle]);
  for (const sec of sections) {
    rows.push([sec.heading]);
    if (sec.table) {
      sec.table.forEach((r) => rows.push(r.map(String)));
    }
    (sec.paragraphs || []).forEach((p) => rows.push([p]));
    (sec.bullets || []).forEach((b) => rows.push([b]));
  }
  const colName = (idx: number) => String.fromCharCode(65 + (idx % 26));
  const sheetRows = rows
    .map((r, rIdx) => {
      const cells = r
        .map((v, cIdx) => `<c r='${colName(cIdx)}${rIdx + 1}' t='inlineStr'><is><t>${xmlEscape(v)}</t></is></c>`)
        .join('');
      return `<row r='${rIdx + 1}'>${cells}</row>`;
    })
    .join('');

  return buildZipBuffer([
    {
      name: '[Content_Types].xml',
      data: "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'><Default Extension='rels' ContentType='application/vnd.openxmlformats-package.relationships+xml'/><Default Extension='xml' ContentType='application/xml'/><Override PartName='/xl/workbook.xml' ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'/><Override PartName='/xl/worksheets/sheet1.xml' ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'/></Types>"
    },
    {
      name: '_rels/.rels',
      data: "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'><Relationship Id='rId1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument' Target='xl/workbook.xml'/></Relationships>"
    },
    {
      name: 'xl/workbook.xml',
      data: "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><workbook xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main' xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'><sheets><sheet name='Sheet1' sheetId='1' r:id='rId1'/></sheets></workbook>"
    },
    {
      name: 'xl/_rels/workbook.xml.rels',
      data: "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'><Relationship Id='rId1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet' Target='worksheets/sheet1.xml'/></Relationships>"
    },
    {
      name: 'xl/worksheets/sheet1.xml',
      data: `<?xml version='1.0' encoding='UTF-8' standalone='yes'?><worksheet xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'><sheetData>${sheetRows}</sheetData></worksheet>`
    }
  ]);
}

function buildPptxBuffer(title: string, subtitle: string, sections: DocumentSectionInput[]): Buffer {
  const slides = [{ heading: title, lines: [subtitle || 'JARVIS Central Export'] }];
  for (const sec of sections) {
    slides.push({
      heading: sec.heading,
      lines: [...(sec.paragraphs || []), ...(sec.bullets || []).map((b) => `- ${b}`)]
    });
  }
  const entries: Array<{ name: string; data: string }> = [
    {
      name: '[Content_Types].xml',
      data: `<?xml version='1.0' encoding='UTF-8' standalone='yes'?><Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'><Default Extension='rels' ContentType='application/vnd.openxmlformats-package.relationships+xml'/><Default Extension='xml' ContentType='application/xml'/><Override PartName='/ppt/presentation.xml' ContentType='application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml'/>${slides
        .map((_, idx) => `<Override PartName='/ppt/slides/slide${idx + 1}.xml' ContentType='application/vnd.openxmlformats-officedocument.presentationml.slide+xml'/>`)
        .join('')}</Types>`
    },
    {
      name: '_rels/.rels',
      data: "<?xml version='1.0' encoding='UTF-8' standalone='yes'?><Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'><Relationship Id='rId1' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument' Target='ppt/presentation.xml'/></Relationships>"
    },
    {
      name: 'ppt/presentation.xml',
      data: `<?xml version='1.0' encoding='UTF-8' standalone='yes'?><p:presentation xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main' xmlns:r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'><p:sldIdLst>${slides
        .map((_, idx) => `<p:sldId id='${256 + idx}' r:id='rId${idx + 1}'/>`)
        .join('')}</p:sldIdLst></p:presentation>`
    },
    {
      name: 'ppt/_rels/presentation.xml.rels',
      data: `<?xml version='1.0' encoding='UTF-8' standalone='yes'?><Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'>${slides
        .map(
          (_, idx) =>
            `<Relationship Id='rId${idx + 1}' Type='http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide' Target='slides/slide${idx + 1}.xml'/>`
        )
        .join('')}</Relationships>`
    }
  ];

  slides.forEach((s, idx) => {
    const body = (s.lines.length ? s.lines : ['']).map((l) => `<a:p><a:r><a:t>${xmlEscape(l)}</a:t></a:r></a:p>`).join('');
    entries.push({
      name: `ppt/slides/slide${idx + 1}.xml`,
      data: `<?xml version='1.0' encoding='UTF-8' standalone='yes'?><p:sld xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main' xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id='1' name=''/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/><p:sp><p:nvSpPr><p:cNvPr id='2' name='Title'/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>${xmlEscape(s.heading)}</a:t></a:r></a:p></p:txBody></p:sp><p:sp><p:nvSpPr><p:cNvPr id='3' name='Body'/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/>${body}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>`
    });
  });

  return buildZipBuffer(entries);
}

export function generatePlatformDocument(input: {
  title: string;
  format: string;
  subtitle?: string;
  author?: string;
  sections?: DocumentSectionInput[];
}): GeneratedDocumentResult {
  const fmt = String(input.format || 'pdf')
    .trim()
    .toLowerCase()
    .replace(/^\./, '');
  const title = (input.title || 'JARVIS Document').trim().slice(0, 140);
  const subtitle = (input.subtitle || '').trim().slice(0, 240);
  const author = (input.author || 'JARVIS Operator').trim().slice(0, 80);
  const sections: DocumentSectionInput[] =
    input.sections && input.sections.length > 0
      ? input.sections
      : [{ heading: 'Overview', paragraphs: [subtitle || title], bullets: ['Generated on JARVIS Central Platform'] }];

  const safeStem = title.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^_+|_+$/g, '') || 'jarvis_document';

  if (fmt === 'pdf') {
    return {
      buffer: buildPdfBuffer(title, subtitle, author, sections),
      filename: `${safeStem}.pdf`,
      format: 'pdf',
      mimeType: MIME_BY_FORMAT.pdf,
      engineUsed: 'node-pdf-1.4'
    };
  }
  if (fmt === 'docx') {
    return {
      buffer: buildDocxBuffer(title, subtitle, sections),
      filename: `${safeStem}.docx`,
      format: 'docx',
      mimeType: MIME_BY_FORMAT.docx,
      engineUsed: 'node-ooxml-docx'
    };
  }
  if (fmt === 'xlsx') {
    return {
      buffer: buildXlsxBuffer(title, subtitle, sections),
      filename: `${safeStem}.xlsx`,
      format: 'xlsx',
      mimeType: MIME_BY_FORMAT.xlsx,
      engineUsed: 'node-ooxml-xlsx'
    };
  }
  if (fmt === 'pptx') {
    return {
      buffer: buildPptxBuffer(title, subtitle, sections),
      filename: `${safeStem}.pptx`,
      format: 'pptx',
      mimeType: MIME_BY_FORMAT.pptx,
      engineUsed: 'node-ooxml-pptx'
    };
  }
  if (fmt === 'csv') {
    const lines = ['Section,Content'];
    sections.forEach((sec) => {
      if (sec.table && sec.table.length > 0) {
        sec.table.forEach((r) => lines.push(r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',')));
      } else {
        const body = [...(sec.paragraphs || []), ...(sec.bullets || [])].join(' ');
        lines.push(`"${sec.heading.replace(/"/g, '""')}","${body.replace(/"/g, '""')}"`);
      }
    });
    return {
      buffer: Buffer.from(lines.join('\n'), 'utf8'),
      filename: `${safeStem}.csv`,
      format: 'csv',
      mimeType: MIME_BY_FORMAT.csv,
      engineUsed: 'node-csv'
    };
  }
  if (fmt === 'html') {
    const body = sections
      .map(
        (s) =>
          `<section><h2>${xmlEscape(s.heading)}</h2>${(s.paragraphs || [])
            .map((p) => `<p>${xmlEscape(p)}</p>`)
            .join('')}${
            s.bullets && s.bullets.length
              ? `<ul>${s.bullets.map((b) => `<li>${xmlEscape(b)}</li>`).join('')}</ul>`
              : ''
          }</section>`
      )
      .join('\n');
    const html = `<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>${xmlEscape(title)}</title></head><body><h1>${xmlEscape(title)}</h1>${subtitle ? `<p><em>${xmlEscape(subtitle)}</em></p>` : ''}${body}</body></html>`;
    return {
      buffer: Buffer.from(html, 'utf8'),
      filename: `${safeStem}.html`,
      format: 'html',
      mimeType: MIME_BY_FORMAT.html,
      engineUsed: 'node-html'
    };
  }
  if (fmt === 'md') {
    const md = [
      `# ${title}`,
      subtitle ? `\n_${subtitle}_` : '',
      ...sections.flatMap((s) => [
        `\n## ${s.heading}`,
        ...(s.paragraphs || []),
        ...(s.bullets || []).map((b) => `- ${b}`)
      ])
    ].join('\n');
    return {
      buffer: Buffer.from(md, 'utf8'),
      filename: `${safeStem}.md`,
      format: 'md',
      mimeType: MIME_BY_FORMAT.md,
      engineUsed: 'node-markdown'
    };
  }
  if (fmt === 'scaffold') {
    const zipBuf = buildZipBuffer([
      { name: `${safeStem}/README.md`, data: `# ${title}\n\n${subtitle || 'Generated by JARVIS Central App Scaffold'}\n` },
      {
        name: `${safeStem}/package.json`,
        data: JSON.stringify({ name: safeStem.toLowerCase(), version: '0.1.0', private: true, type: 'module' }, null, 2)
      },
      {
        name: `${safeStem}/src/index.ts`,
        data: `export function main(): string {\n  return ${JSON.stringify(`${title} ready`)};\n}\n`
      }
    ]);
    return {
      buffer: zipBuf,
      filename: `${safeStem}_scaffold.zip`,
      format: 'scaffold',
      mimeType: MIME_BY_FORMAT.scaffold,
      engineUsed: 'node-app-scaffold'
    };
  }
  if (fmt === 'txt') {
    const txt = [
      title,
      '='.repeat(title.length),
      subtitle,
      ...sections.flatMap((s) => [`\n${s.heading}`, ...(s.paragraphs || []), ...(s.bullets || []).map((b) => `* ${b}`)])
    ].join('\n');
    return {
      buffer: Buffer.from(txt, 'utf8'),
      filename: `${safeStem}.txt`,
      format: 'txt',
      mimeType: MIME_BY_FORMAT.txt,
      engineUsed: 'node-text'
    };
  }

  throw new Error(`Unsupported document format '${fmt}'.`);
}
