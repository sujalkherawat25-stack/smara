export type ContextFile = { name: string; path: string; directory: boolean; size: number };
export type ProjectListing = { path: string; entries: ContextFile[]; truncated: boolean };

/** `shown` are the selected pictures that travel with the message itself, so no tool is needed to look at them. */
export function contextMessage(draft: string, files: ContextFile[], shown: ReadonlySet<string> = new Set()): string {
  if (!files.length) return draft;
  const listed = files.map(file => shown.has(file.path) ? { path: file.path, attached_as_picture: true } : { path: file.path });
  const seen = shown.size ? " The ones marked attached_as_picture are attached to this message: look at them directly." : "";
  return `${draft}\n\nSelected project files (paths relative to the current project):\n${JSON.stringify(listed, null, 2)}\nRead the relevant files using tools. Use image_analyze for image questions or document_ocr for scanned documents when needed; these tools ask before uploading to Sarvam. Do not invent unread contents.${seen}`;
}
