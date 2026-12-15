// Shared confirmation store for irreversible and bulk destructive actions.
// Mounted once via ConfirmDialog.svelte in App.svelte; callers await `confirmAction(...)`.

export interface ConfirmOptions {
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
}

export interface ConfirmRequest {
  title: string;
  message: string;
  confirmLabel: string;
  cancelLabel: string;
  danger: boolean;
}

class ConfirmStore {
  current = $state<ConfirmRequest | null>(null);
  #pending: ((ok: boolean) => void) | null = null;

  ask(options: ConfirmOptions): Promise<boolean> {
    if (this.#pending) {
      const prev = this.#pending;
      this.#pending = null;
      prev(false);
    }
    this.current = {
      title: options.title,
      message: options.message,
      confirmLabel: options.confirmLabel ?? 'Confirm',
      cancelLabel: options.cancelLabel ?? 'Cancel',
      danger: options.danger ?? true,
    };
    return new Promise<boolean>((resolve) => {
      this.#pending = resolve;
    });
  }

  resolve(ok: boolean) {
    const done = this.#pending;
    this.#pending = null;
    this.current = null;
    done?.(ok);
  }
}

export const confirmDialog = new ConfirmStore();

export function confirmAction(options: ConfirmOptions): Promise<boolean> {
  return confirmDialog.ask(options);
}
