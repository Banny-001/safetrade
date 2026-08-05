"use client";

import { useState, useRef, useEffect } from "react";

// Port 8001, not 8000 - something in Docker Desktop is squatting on 8000
// on this machine (its listener answers with a bare 404, no /chat route,
// for both "localhost" and 127.0.0.1). Run the backend with
// `uvicorn main:app --reload --port 8001` to match.
const API = "http://127.0.0.1:8001";

// Fixed demo "phone numbers" for the two test roles. Using real-looking
// numbers (not "web:xyz") matters because the seller has to type the
// buyer's WhatsApp number mid-conversation - it has to match exactly what
// the buyer role sends as, the same way two real phones would.
const SELLER_ID = "254700000001";
const BUYER_ID = "254708729680";

type Role = "seller" | "buyer";

interface ButtonOpt {
  id: string;
  title: string;
}

interface Msg {
  id: number;
  from: "me" | "bot"; // "me" = whoever owns this thread; the other party never appears directly
  text: string;
  time: string;
  // Confirm/Deny-style reply buttons attached to this message (mirrors a
  // real WhatsApp interactive button message) - clicking one sends its id,
  // exactly like tapping the button would on a real phone.
  buttons?: ButtonOpt[];
}

const now = () =>
  new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

const introFor = (role: Role) =>
  role === "seller"
    ? `Connected to SafeTrade bot. This is the Seller's private chat - the Buyer can't see this thread, and you won't see theirs. Type "hi" then "DEAL" to start, reply SELLER when asked your role, then send ${BUYER_ID} to link up with the Buyer role on this page.`
    : `Connected to SafeTrade bot. This is the Buyer's private chat - the Seller can't see this thread, and you won't see theirs. Either of you can start the deal - once a seller links up with you, you'll get a message here, or you can type "hi" then "DEAL", reply BUYER, then send ${SELLER_ID} to introduce the seller yourself.`;

export default function SafeTradeLiveChat() {
  // Two completely separate histories, one per role - mirrors reality:
  // buyer and seller each only ever see their own private chat with the bot.
  const [threads, setThreads] = useState<Record<Role, Msg[]>>({
    seller: [{ id: 0, from: "bot", text: introFor("seller"), time: now() }],
    buyer: [{ id: 0, from: "bot", text: introFor("buyer"), time: now() }],
  });
  const [role, setRole] = useState<Role>("seller");
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [resetting, setResetting] = useState(false);
  const idRef = useRef(1);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [threads, role, sending]);

  const idFor = (r: Role) => (r === "seller" ? SELLER_ID : BUYER_ID);
  const roleFor = (id: string): Role | null =>
    id === SELLER_ID ? "seller" : id === BUYER_ID ? "buyer" : null;

  const append = (r: Role, msg: Omit<Msg, "id">) =>
    setThreads((prev) => ({
      ...prev,
      [r]: [...prev[r], { id: idRef.current++, ...msg }],
    }));

  const send = async (text: string) => {
    const t = text.trim();
    if (!t || sending) return;
    const actingAs = role;
    append(actingAs, { from: "me", text: t, time: now() });
    setInput("");
    setSending(true);
    try {
      const res = await fetch(`${API}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: idFor(actingAs), text: t }),
      });
      const data = await res.json();
      // The bot's direct reply goes only into the sender's own thread.
      if (data.reply) {
        append(actingAs, {
          from: "bot",
          text: data.reply,
          time: now(),
          buttons: data.buttons?.length ? data.buttons : undefined,
        });
      }
      // Anything the bot "notified" goes only into that recipient's thread -
      // this is the part that was leaking across roles before: the other
      // party's phone would show this, not the sender's.
      for (const n of data.notified || []) {
        const toRole = roleFor(n.to);
        if (toRole) {
          append(toRole, {
            from: "bot",
            text: n.message,
            time: now(),
            buttons: n.buttons?.length ? n.buttons : undefined,
          });
        }
      }
    } catch {
      append(actingAs, {
        from: "bot",
        text: "⚠ Could not reach the server. Is FastAPI running on port 8000?",
        time: now(),
      });
    } finally {
      setSending(false);
    }
  };

  // Clears both sides' backend sessions and restarts the local threads -
  // use this whenever a test run got abandoned mid-deal, so Seller and
  // Buyer don't end up resuming two different stale transactions next time.
  const resetDemo = async () => {
    if (resetting) return;
    setResetting(true);
    try {
      await fetch(`${API}/dev/reset`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids: [SELLER_ID, BUYER_ID] }),
      });
    } catch {
      // Backend unreachable - still reset the local view below so the UI
      // isn't stuck showing a half-finished conversation.
    } finally {
      setThreads({
        seller: [{ id: 0, from: "bot", text: introFor("seller"), time: now() }],
        buyer: [{ id: 0, from: "bot", text: introFor("buyer"), time: now() }],
      });
      idRef.current = 1;
      setResetting(false);
    }
  };

  const visible = threads[role];

  return (
    <div className="mx-auto flex h-[680px] w-full max-w-md flex-col overflow-hidden rounded-2xl border border-slate-200 bg-slate-50 shadow-sm">
      <div className="flex items-center gap-3 bg-emerald-700 px-4 py-3 text-white">
        <div className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-600 text-sm font-medium">
          ST
        </div>
        <div className="flex-1">
          <div className="text-sm font-medium leading-tight">SafeTrade bot</div>
          <div className="text-xs text-emerald-100">
            Live · viewing {role === "seller" ? "Seller's" : "Buyer's"} private chat
          </div>
        </div>
        <button
          onClick={resetDemo}
          disabled={resetting}
          title="Clear both sides' sessions and start a fresh deal"
          className="rounded-full border border-emerald-400 px-3 py-1 text-xs font-medium text-emerald-50 hover:bg-emerald-600 disabled:opacity-50"
        >
          {resetting ? "Resetting…" : "Reset demo"}
        </button>
      </div>

      {/* Role switcher - switches which private phone/thread you're viewing */}
      <div className="flex items-center gap-2 border-b border-slate-200 bg-white px-3 py-2">
        <span className="text-xs text-slate-500">Viewing as:</span>
        <button
          onClick={() => setRole("seller")}
          className={`rounded-full px-3 py-1 text-xs font-medium ${
            role === "seller" ? "bg-slate-800 text-white" : "border border-slate-300 text-slate-600 hover:bg-slate-50"
          }`}
        >
          Seller ({SELLER_ID})
        </button>
        <button
          onClick={() => setRole("buyer")}
          className={`rounded-full px-3 py-1 text-xs font-medium ${
            role === "buyer" ? "bg-emerald-600 text-white" : "border border-slate-300 text-slate-600 hover:bg-slate-50"
          }`}
        >
          Buyer ({BUYER_ID})
        </button>
      </div>

      <div className="flex-1 space-y-2.5 overflow-y-auto px-4 py-4">
        {visible.map((m) => (
          <div key={m.id} className={`flex ${m.from === "me" ? "justify-end" : "justify-start"}`}>
            <div
              className={`max-w-[82%] whitespace-pre-line rounded-2xl px-3.5 py-2 text-sm leading-relaxed ${
                m.from === "me"
                  ? "rounded-br-sm bg-emerald-600 text-white"
                  : "rounded-bl-sm border border-slate-200 bg-white text-slate-800"
              }`}
            >
              {m.from === "bot" && (
                <div className="mb-0.5 text-[11px] font-medium text-slate-400">SafeTrade</div>
              )}
              {m.text}
              {m.buttons && m.buttons.length > 0 && (
                <div className="mt-2.5 flex flex-col gap-1.5 border-t border-slate-100 pt-2.5">
                  {m.buttons.map((b) => (
                    <button
                      key={b.id}
                      type="button"
                      disabled={sending}
                      onClick={() => send(b.id)}
                      className="rounded-full border border-emerald-600 px-3 py-1.5 text-xs font-medium text-emerald-700 hover:bg-emerald-50 disabled:opacity-50"
                    >
                      {b.title}
                    </button>
                  ))}
                </div>
              )}
              <div className={`mt-1 text-right text-[10px] ${m.from === "me" ? "text-emerald-100" : "text-slate-400"}`}>
                {m.time}
              </div>
            </div>
          </div>
        ))}
        {sending && (
          <div className="flex justify-start">
            <div className="rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-4 py-3 text-xs text-slate-400">
              typing…
            </div>
          </div>
        )}
        <div ref={endRef} />
      </div>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          send(input);
        }}
        className="flex items-center gap-2 border-t border-slate-200 bg-white px-3 py-3"
      >
        <input
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={`Type as ${role === "seller" ? "Seller" : "Buyer"}…`}
          // Explicit text/placeholder colors: the input has a light
          // (slate-50) background always, but without these it inherits
          // `color` from <body>, which flips to near-white under
          // prefers-color-scheme: dark (see globals.css) - making typed
          // text invisible against the light input.
          className="flex-1 rounded-full border border-slate-300 bg-slate-50 px-4 py-2 text-sm text-slate-900 placeholder-slate-400 outline-none focus:border-emerald-500"
        />
        <button
          type="submit"
          disabled={sending}
          className="flex h-9 w-9 items-center justify-center rounded-full bg-emerald-600 text-white hover:bg-emerald-500 disabled:opacity-50"
          aria-label="Send"
        >
          →
        </button>
      </form>
    </div>
  );
}
