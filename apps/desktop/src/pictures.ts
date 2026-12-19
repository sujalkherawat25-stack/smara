/**
 * Pictures the owner adds to a message: pasted, dropped, chosen from the PC, or attached from the project. A new one is made
 * small enough to travel with every later step of the chat, saved in the project (so Smara can also use the file), and handed
 * to the model as a picture.
 */
export const MAX_PICTURES = 6;
export const MAX_SOURCE_BYTES = 30 * 1024 * 1024;
export const MAX_EDGE = 1600;
/** A small PNG (a screenshot of text, usually) is kept exactly as it is. */
export const KEEP_PNG_BYTES = 600_000;
export const PICTURE_ONLY_TEXT = "Look at the attached picture.";
export const PICTURE_ACCEPT = "image/png,image/jpeg,image/webp,image/gif,image/bmp";

/** `saved` is where it was put in the project, once it has been; a second try of the same message reuses it. */
export type PendingPicture = { id: string; name: string; dataUrl: string; saved?: string };

export const isPictureType = (type: string) => PICTURE_ACCEPT.split(",").includes(type.toLowerCase());
export const isPicturePath = (path: string) => /\.(png|jpe?g|webp|gif)$/i.test(path);

/**
 * The pictures in a paste. Cells from Excel or a paragraph from Word put a snapshot on the clipboard next to the text, so
 * when there is text, it is what the owner meant to paste.
 */
export function pastedPictures(data: { getData(type: string): string; files: ArrayLike<File> } | null | undefined): File[] {
  if (!data || data.getData("text/plain").trim()) return [];
  return Array.from(data.files).filter(file => isPictureType(file.type));
}

export function fitWithin(width: number, height: number, edge = MAX_EDGE): { width: number; height: number } {
  const scale = Math.min(1, edge / Math.max(width, height, 1));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

export const joinPath = (folder: string, relative: string) => {
  const slash = folder.includes("\\") ? "\\" : "/";
  return `${folder.replace(/[\\/]+$/, "")}${slash}${relative.replace(/[\\/]+/g, slash)}`;
};

export const textInput = (text: string) => ({ type: "text" as const, text, text_elements: [] });
export const pictureInput = (path: string) => ({ type: "localImage" as const, path });

/** Of Sarvam's chat models only Gemma 4 takes pictures. Must agree with model_sees_pictures in native_provider.py. */
export function modelReadsPictures(profile: { model: string; base_url: string } | undefined): boolean {
  if (!profile) return true;
  return !/^https:\/\/api\.sarvam\.ai(\/|$)/i.test(profile.base_url) || profile.model === "gemma4";
}

const readAsDataUrl = (blob: Blob) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result));
  reader.onerror = () => reject(new Error("That picture could not be read."));
  reader.readAsDataURL(blob);
});

/** The picture as a PNG or JPEG data URL, no wider or taller than MAX_EDGE. */
export async function preparePicture(file: File): Promise<string> {
  if (file.size > MAX_SOURCE_BYTES) throw new Error(`${file.name || "That picture"} is larger than 30 MB.`);
  const bitmap = await createImageBitmap(file).catch(() => { throw new Error(`${file.name || "That file"} is not a picture Smara can open. Save it as JPG or PNG.`); });
  try {
    const size = fitWithin(bitmap.width, bitmap.height);
    if (file.type === "image/png" && file.size <= KEEP_PNG_BYTES && size.width === bitmap.width) return await readAsDataUrl(file);
    const canvas = document.createElement("canvas");
    canvas.width = size.width; canvas.height = size.height;
    const draw = canvas.getContext("2d");
    if (!draw) throw new Error("This PC could not prepare the picture.");
    draw.fillStyle = "#fff"; draw.fillRect(0, 0, size.width, size.height);      // see-through areas must not turn black
    draw.imageSmoothingQuality = "high";
    draw.drawImage(bitmap, 0, 0, size.width, size.height);
    return canvas.toDataURL("image/jpeg", 0.85);
  } finally { bitmap.close(); }
}
