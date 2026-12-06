/**
 * Safari-safe base64 CSV download helper.
 *
 * Decodes base64 to raw UTF-8 bytes so multibyte CJK characters are preserved,
 * and delays URL.revokeObjectURL by 10s so Safari finishes initiating the download.
 */
export function downloadBase64Csv(contentBase64: string, filename: string): void {
  const binary = window.atob(contentBase64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }

  const blob = new Blob([bytes], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);

  window.setTimeout(() => {
    URL.revokeObjectURL(url);
  }, 10_000);
}
