"use client";

import { useEffect, useRef, useState } from "react";
import { LoaderCircle, Trash2 } from "lucide-react";
import { api } from "@/lib/api";

type Deleted = Awaited<ReturnType<typeof api.deleteMyData>>;
type Props = { onDeleted: (d: Deleted) => void; onError: (e: unknown) => void };

const WORD = "DELETE";

export default function DeleteMyData({ onDeleted, onError }: Props) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1.5 rounded-sm border border-border px-3 py-1.5 text-sm"
      >
        <Trash2 size={16} aria-hidden /> Delete my data
      </button>
      {open && <Confirm onClose={() => setOpen(false)} onDeleted={onDeleted} onError={onError} />}
    </>
  );
}

function Confirm({ onClose, onDeleted, onError }: Props & { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal(); // effects run twice in dev
  }, []);

  async function remove() {
    setBusy(true);
    try {
      const deleted = await api.deleteMyData();
      onClose();
      onDeleted(deleted);
    } catch (e) {
      onClose();
      onError(e);
    }
  }

  return (
    <dialog
      ref={dialog}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      aria-labelledby="delete-title"
      aria-describedby="delete-desc"
      className="m-auto w-[min(30rem,calc(100vw-2rem))]  border border-border bg-background p-0 text-foreground"
    >
      <form
        className="space-y-3 p-5"
        onSubmit={(e) => {
          e.preventDefault();
          if (typed === WORD) remove();
        }}
      >
        <h2 id="delete-title" className="text-lg font-semibold">
          Delete all your data?
        </h2>
        <div id="delete-desc" className="space-y-2 text-sm text-muted">
          <p>
            This permanently deletes every statement and transaction in your account, including your category
            corrections. It cannot be undone. Your sign-in stays, so you can start again.
          </p>
          <p>
            If an admin has already retrained the shared model on your corrections, the model keeps what it learned until
            its next retrain.
          </p>
        </div>
        <label className="block text-sm">
          Type <span className="font-mono font-semibold text-foreground">{WORD}</span> to confirm
          <input
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            autoComplete="off"
            autoFocus
            className="mt-1 w-full rounded-sm border border-border bg-background px-3 py-1.5 font-mono"
          />
        </label>
        <div className="flex justify-end gap-3 pt-2">
          <button type="button" onClick={onClose} disabled={busy} className="rounded-sm border border-border px-4 py-2 text-sm">
            Cancel
          </button>
          <button
            type="submit"
            disabled={busy || typed !== WORD}
            className="inline-flex items-center gap-2 rounded-sm bg-critical px-4 py-2 text-sm font-medium text-background disabled:opacity-50"
          >
            {busy && <LoaderCircle size={16} className="animate-spin" aria-hidden />}
            Delete everything
          </button>
        </div>
      </form>
    </dialog>
  );
}
