<script lang="ts">
  import { confirmDialog } from '../lib/confirm.svelte';
  import { trapFocus } from '../lib/focustrap';

  let cancelBtn = $state<HTMLButtonElement | undefined>();

  $effect(() => {
    if (confirmDialog.current && cancelBtn) {
      cancelBtn.focus({ preventScroll: true });
    }
  });
</script>

{#if confirmDialog.current}
  {@const req = confirmDialog.current}
  <button
    type="button"
    class="confirm-scrim"
    aria-label="Close"
    tabindex="-1"
    onclick={() => confirmDialog.resolve(false)}
  ></button>
  <div
    class="confirm-dialog"
    role="alertdialog"
    aria-modal="true"
    aria-labelledby="confirm-dialog-title"
    aria-describedby="confirm-dialog-message"
    use:trapFocus={{ onescape: () => confirmDialog.resolve(false) }}
  >
    <h2 id="confirm-dialog-title">{req.title}</h2>
    <p id="confirm-dialog-message">{req.message}</p>
    <div class="confirm-actions">
      <button
        type="button"
        class="secondary confirm-cancel"
        bind:this={cancelBtn}
        onclick={() => confirmDialog.resolve(false)}
      >
        {req.cancelLabel}
      </button>
      <button
        type="button"
        class={req.danger ? 'confirm-danger' : 'primary'}
        onclick={() => confirmDialog.resolve(true)}
      >
        {req.confirmLabel}
      </button>
    </div>
  </div>
{/if}

<style>
  .confirm-scrim {
    position: fixed;
    inset: 0;
    z-index: 80;
    background: rgb(0 0 0 / 0.48);
    border: 0;
    padding: 0;
  }

  .confirm-dialog {
    position: fixed;
    z-index: 81;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: min(420px, calc(100vw - 32px));
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 12px;
    padding: 20px;
    box-shadow: 0 24px 64px rgb(0 0 0 / 0.42);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .confirm-dialog h2 {
    margin: 0;
    font-size: 1.05rem;
    font-weight: 600;
    color: var(--text);
  }

  .confirm-dialog p {
    margin: 0;
    font-size: var(--fs-sm, 0.9rem);
    line-height: 1.5;
    color: var(--muted);
  }

  .confirm-actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 8px;
  }

  .confirm-cancel:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }

  .confirm-danger {
    padding: 6px 14px;
    background: var(--danger-fill);
    color: var(--on-accent-fill);
    border-radius: 6px;
    font-weight: 600;
    box-shadow: 0 1px 2px color-mix(in srgb, var(--danger-fill) 40%, transparent);
  }

  .confirm-danger:hover {
    background: color-mix(in srgb, var(--danger-fill) 88%, black);
  }

  .confirm-danger:active {
    scale: 0.97;
  }

  .confirm-danger:focus-visible {
    outline: 2px solid var(--danger);
    outline-offset: 2px;
  }
</style>
