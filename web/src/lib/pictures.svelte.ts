// Pictures drawn from memory. An <img> cannot send the token, so a picture is fetched with it and
// shown from an object URL, which holds the whole file until it is given back. The task window and
// chat each keep one of these: a picture is downloaded once however often it is asked for, and
// forgetting it stops its download or frees its memory.

import { untrack } from 'svelte';
import { authHeaders } from './api';
import { board } from './store.svelte';

export class Pictures {
  /** Picture id -> object URL. */
  urls = $state<Record<string, string>>({});
  /** What is in `urls`, the one kept longest first. */
  #kept = new Set<string>();
  /** Downloads on their way, so nothing is asked for twice and each can be stopped. */
  #coming = new Map<string, AbortController>();
  #path: string;
  #limit: number;

  /** `path` is the API folder the files are in; past `limit` the one kept longest is forgotten. */
  constructor(path: string, limit = Infinity) {
    this.#path = path;
    this.#limit = limit;
  }

  /** Fetch a file's picture unless it is here or on its way; a file that is no image is left alone.
   * Effects call this for a whole list of files, so nothing here is read from `urls`: a picture
   * that lands or is forgotten does not run them again. */
  async load(f: { id: string; content_type: string }) {
    if (!f.content_type.startsWith('image/')) return;
    if (this.#coming.has(f.id) || this.#kept.has(f.id)) return;
    const stop = new AbortController();
    this.#coming.set(f.id, stop);
    let blob: Blob | null = null;
    try {
      const res = await fetch(`/api/v1${this.#path}/${f.id}`, { headers: authHeaders(board.token), signal: stop.signal });
      if (res.ok) blob = await res.blob();
    } catch {
      // Stopped, or the line dropped: the file shows as its name, and the next call asks again.
    }
    if (this.#coming.get(f.id) !== stop) return; // forgotten meanwhile
    this.#coming.delete(f.id);
    if (blob) this.keep(f.id, blob);
  }

  /** Hold `blob` as this picture: one that landed, or one just uploaded from here. */
  keep(id: string, blob: Blob) {
    this.forget(id);
    this.urls[id] = URL.createObjectURL(blob);
    this.#kept.add(id);
    for (const old of [...this.#kept].slice(0, -this.#limit)) this.forget(old);
  }

  forget(id: string) {
    this.#coming.get(id)?.abort();
    this.#coming.delete(id);
    if (!this.#kept.delete(id)) return;
    URL.revokeObjectURL(untrack(() => this.urls[id]));
    delete this.urls[id];
  }

  clear() {
    for (const id of [...this.#coming.keys(), ...this.#kept]) this.forget(id);
    this.urls = {};
  }
}
