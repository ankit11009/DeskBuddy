export const messages: Record<string, string> = {
  duplicate_document: "You already uploaded this file.",
  upload_too_large: "The file exceeds your upload limit.",
  storage_limit: "Your document storage quota is full.",
  job_limit: "Your processing queue is full. Try again after an upload finishes.",
  invalid_text: "Save the file as UTF-8 text and try again.",
  empty_file: "Choose a file that contains text.",
  unsupported_format: "Choose a PDF, TXT, or Markdown file.",
  invalid_pdf: "This file lacks a PDF header.",
  corrupt_pdf: "This PDF could not be read.",
  encrypted_pdf: "Upload an unencrypted copy of this PDF.",
  no_extractable_text: "No extractable text was found. Image-only PDFs require OCR.",
  page_limit: "The PDF contains too many pages.",
  text_limit: "The extracted text exceeds the processing limit.",
  chunk_limit: "This document requires too many chunks.",
  parse_limit: "This file exceeded the parsing resource limit.",
  retry_exhausted: "Processing stopped after repeated interruptions.",
};

