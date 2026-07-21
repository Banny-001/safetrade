"use client";

import { useState, useRef, useEffect } from "react";

type Sender = "bot" | "seller" | "buyer" | "admin";

interface Message {
  id: number;
  sender: Sender;
  text: string;
  time: string;
  image?: boolean;
}

type Step =
  | "INTRO"
  | "SUMMARIZE"
  | "CONFIRM"
  | "PAY"
  | "ADMIN"
  | "SHIP"
  | "RECEIVE"
  | "DONE";

const PRODUCT = 3000;
const SHIPPING = 300;
const TOTAL = PRODUCT + SHIPPING;
const money = (n: number) => "KES " + n.toLocaleString();

const now = () =>
  new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

const statusFor = (step: Step): { label: string; color: string } => {
  switch (step) {
    case "INTRO":
      return { label: "Listening", color: "bg-slate-200 text-slate-600" };
    case "SUMMARIZE":
      return { label: "Summarised", color: "bg-slate-200 text-slate-700" };
    case "CONFIRM":
      return { label: "Awaiting confirmation", color: "bg-amber-200 text-amber-800" };
    case "PAY":
      return { label: "Awaiting payment", color: "bg-amber-200 text-amber-800" };
    case "ADMIN":
      return { label: "In escrow — verifying", color: "bg-blue-200 text-blue-800" };
    case "SHIP":
      return { label: "Paid — awaiting dispatch", color: "bg-emerald-200 text-emerald-800" };
    case "RECEIVE":
      return { label: "Shipped — in transit", color: "bg-blue-200 text-blue-800" };
    case "DONE":
      return { label: "Completed", color: "bg-emerald-600 text-white" };
  }
};

const roleStyle: Record<Sender, { label: string; align: string; bubble: string; tag: string }> = {
  bot: {
    label: "SafeTrade",
    align: "justify-center",
    bubble: "bg-emerald-50 border border-emerald-200 text-emerald-900",
    tag: "text-emerald-700",
  },
  seller: {
    label: "Seller",
    align: "justify-start",
    bubble: "bg-white border border-slate-200 text-slate-800",
    tag: "text-slate-500",
  },
  buyer: {
    label: "Buyer",
    align: "justify-end",
    bubble: "bg-emerald-600 text-white",
    tag: "text-emerald-100",
  },
  admin: {
    label: "Admin",
    align: "justify-center",
    bubble: "bg-amber-50 border border-amber-200 text-amber-900",
    tag: "text-amber-700",
  },
};

export default function SafeTradeChat() {
  const [messages, setMessages] = useState<Message[]>([]);
  const [step, setStep] = useState<Step>("INTRO");
  const [sellerOk, setSellerOk] = useState(false);
  const [buyerOk, setBuyerOk] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);
  const idRef = useRef(1);
  const txId = "TX7482";

  const add = (sender: Sender, text: string, image = false) =>
    setMessages((m) => [
      ...m,
      { id: idRef.current++, sender, text, time: now(), image },
    ]);

  const addBot = (text: string) => {
    setTimeout(() => add("bot", text), 400);
  };

  useEffect(() => {
    setMessages([
      {
        id: 0,
        sender: "bot",
        text:
          "Hi, I'm SafeTrade 🛡 — added to protect this deal. I'll follow your chat, and once you agree on a price I'll hold the buyer's money safely in escrow until the item is delivered.",
        time: now(),
      },
      { id: 1, sender: "seller", text: "The bag is 3,000. Delivery by bus is 300.", time: now() },
      { id: 2, sender: "buyer", text: "Okay deal, 3,000 for the bag plus 300 shipping.", time: now() },
    ]);
    idRef.current = 3;
    setStep("SUMMARIZE");
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    if (step === "CONFIRM" && sellerOk && buyerOk) {
      setStep("PAY");
      addBot(
        `Both parties confirmed \n\nBuyer, please pay ${money(TOTAL)} to secure the deal. SafeTrade holds it — the seller is only paid after you receive the bag.`
      );
    }
  }, [sellerOk, buyerOk, step]);

  const summarize = () => {
    setStep("CONFIRM");
    addBot(
      `Here's what I understood:\n\n• Item: Handbag\n• Price: ${money(PRODUCT)}\n• Shipping: ${money(SHIPPING)} (bus)\n• Total: ${money(TOTAL)}\n\nSeller and Buyer, please both confirm this is correct.`
    );
  };

  const pay = () => {
    add("buyer", `Paid ${money(TOTAL)}.`);
    setStep("ADMIN");
    addBot(
      `Payment received and locked in escrow 🔒 (${txId}). Verifying the deposit before we notify the seller.`
    );
  };

  const adminConfirm = () => {
    add("admin", "Payment verified in the SafeTrade account.");
    setStep("SHIP");
    addBot(
      "Funds confirmed in escrow. Seller — you're cleared to ship. Send the bag, then mark it shipped and attach a photo of the parcel."
    );
  };

  const ship = () => {
    add("seller", "Shipped via Easy Coach, parcel no. EC5567.", true);
    setStep("RECEIVE");
    addBot(
      "Dispatch noted and the buyer has been notified. Buyer — once you receive and check the bag, confirm receipt to release the funds."
    );
  };

  const receive = () => {
    add("buyer", "Received the bag, all good.");
    setStep("DONE");
    addBot(
      `Confirmed ✅ ${money(PRODUCT)} released to the seller and ${money(
        SHIPPING
      )} covers shipping. ${txId} is complete — thanks for trading safely.`
    );
  };

  const reset = () => {
    idRef.current = 3;
    setSellerOk(false);
    setBuyerOk(false);
    setStep("SUMMARIZE");
    setMessages([
      {
        id: 0,
        sender: "bot",
        text:
          "Hi, I'm SafeTrade 🛡 — added to protect this deal. I'll follow your chat, and once you agree on a price I'll hold the buyer's money safely in escrow until the item is delivered.",
        time: now(),
      },
      { id: 1, sender: "seller", text: "The bag is 3,000. Delivery by bus is 300.", time: now() },
      { id: 2, sender: "buyer", text: "Okay deal, 3,000 for the bag plus 300 shipping.", time: now() },
    ]);
  };

  const status = statusFor(step);

  return (
    <div className="mx-auto flex h-[680px] w-full max-w-md flex-col overflow-hidden rounded-2xl border border-slate-200 bg-slate-50 shadow-sm">
      {/* Header */}
      <div className="flex items-center justify-between bg-emerald-700 px-4 py-3 text-white">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-600 text-sm font-medium">
            ST
          </div>
          <div>
            <div className="text-sm font-medium leading-tight">Deal chat</div>
            <div className="text-xs text-emerald-100">Buyer · Seller · SafeTrade bot</div>
          </div>
        </div>
        <button
          onClick={reset}
          className="rounded-lg bg-emerald-600 px-2.5 py-1 text-xs text-white hover:bg-emerald-500"
        >
          Reset
        </button>
      </div>

      {/* Status bar */}
      <div className="flex items-center justify-between border-b border-slate-200 bg-white px-4 py-2">
        <span className="text-xs text-slate-500">{txId}</span>
        <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${status.color}`}>
          {status.label}
        </span>
      </div>

      {/* Messages */}
      <div className="flex-1 space-y-2.5 overflow-y-auto px-4 py-4">
        {messages.map((m) => {
          const r = roleStyle[m.sender];
          return (
            <div key={m.id} className={`flex ${r.align}`}>
              <div className={`max-w-[82%] rounded-2xl px-3.5 py-2 ${r.bubble}`}>
                <div className={`mb-0.5 text-[11px] font-medium ${r.tag}`}>{r.label}</div>
                <div className="whitespace-pre-line text-sm leading-relaxed">{m.text}</div>
                {m.image && (
                  <div className="mt-2 flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-500">
                    <span className="flex h-8 w-8 items-center justify-center rounded bg-slate-200">IMG</span>
                    parcel_photo.jpg
                  </div>
                )}
                <div className={`mt-1 text-right text-[10px] ${r.tag}`}>{m.time}</div>
              </div>
            </div>
          );
        })}
        <div ref={endRef} />
      </div>

      {/* Action bar — each button represents what one party does */}
      <div className="border-t border-slate-200 bg-white px-4 py-3">
        {step === "SUMMARIZE" && (
          <button onClick={summarize} className="w-full rounded-lg bg-emerald-600 py-2.5 text-sm font-medium text-white hover:bg-emerald-500">
            Bot: summarise &amp; propose price
          </button>
        )}

        {step === "CONFIRM" && (
          <div className="flex gap-2">
            <button
              onClick={() => setSellerOk(true)}
              disabled={sellerOk}
              className={`flex-1 rounded-lg py-2.5 text-sm font-medium ${sellerOk ? "bg-emerald-100 text-emerald-700" : "border border-slate-300 text-slate-700 hover:bg-slate-50"}`}
            >
              {sellerOk ? "Seller confirmed ✓" : "Seller confirms"}
            </button>
            <button
              onClick={() => setBuyerOk(true)}
              disabled={buyerOk}
              className={`flex-1 rounded-lg py-2.5 text-sm font-medium ${buyerOk ? "bg-emerald-100 text-emerald-700" : "border border-slate-300 text-slate-700 hover:bg-slate-50"}`}
            >
              {buyerOk ? "Buyer confirmed ✓" : "Buyer confirms"}
            </button>
          </div>
        )}

        {step === "PAY" && (
          <button onClick={pay} className="w-full rounded-lg bg-emerald-600 py-2.5 text-sm font-medium text-white hover:bg-emerald-500">
            Buyer: pay {money(TOTAL)} to escrow
          </button>
        )}

        {step === "ADMIN" && (
          <button onClick={adminConfirm} className="w-full rounded-lg bg-amber-500 py-2.5 text-sm font-medium text-white hover:bg-amber-400">
            Admin: confirm payment received
          </button>
        )}

        {step === "SHIP" && (
          <button onClick={ship} className="w-full rounded-lg bg-emerald-600 py-2.5 text-sm font-medium text-white hover:bg-emerald-500">
            Seller: mark shipped + photo
          </button>
        )}

        {step === "RECEIVE" && (
          <button onClick={receive} className="w-full rounded-lg bg-emerald-600 py-2.5 text-sm font-medium text-white hover:bg-emerald-500">
            Buyer: confirm item received
          </button>
        )}

        {step === "DONE" && (
          <button onClick={reset} className="w-full rounded-lg border border-slate-300 py-2.5 text-sm font-medium text-slate-700 hover:bg-slate-50">
            Run the demo again
          </button>
        )}
      </div>
    </div>
  );
}