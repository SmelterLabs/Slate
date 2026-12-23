// Parses one Word or Excel file for lib/office, away from the page's own thread, and answers once.
// The page ends the worker after the answer, or when the answer takes too long.
import type { OfficeReply, OfficeRequest } from './office';
import { parseDocx, parseWorkbook, TooLargeToPreview } from './officeparse';

self.onmessage = async ({ data: { kind, buf } }: MessageEvent<OfficeRequest>) => {
  let reply: OfficeReply;
  try {
    reply = { parts: kind === 'docx' ? await parseDocx(buf) : await parseWorkbook(buf) };
  } catch (e) {
    const why = e instanceof Error ? e.message : String(e);
    reply = e instanceof TooLargeToPreview ? { tooLarge: why } : { error: why };
  }
  self.postMessage(reply);
};
