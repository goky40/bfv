import { FormEvent, RefObject } from "react";
import { Session } from "@supabase/supabase-js";
import { StyledUserName } from "./FruitIcon";
import { checkSuspiciousLinks } from "../lib/bfvMath";
import { t } from "../lib/i18n";
import { ChatMessageRow, Lang, ProfileRow } from "../lib/types";

interface GlobalChatPanelProps {
  lang: Lang;
  session: Session | null;
  banState: { banned: boolean; reason: string };
  canModerate: boolean;
  chatRoom: string;
  chatInput: string;
  messages: ChatMessageRow[];
  profiles: Record<string, ProfileRow>;
  chatBoxRef: RefObject<HTMLDivElement | null>;
  onChatRoomChange: (room: string) => void;
  onChatInputChange: (val: string) => void;
  onSendChat: (e: FormEvent) => void;
  onDeleteChatMessage: (id: number) => void;
  onClearChatRoom: (room: string) => void;
}

export function GlobalChatPanel({
  lang,
  session,
  banState,
  canModerate,
  chatRoom,
  chatInput,
  messages,
  profiles,
  chatBoxRef,
  onChatRoomChange,
  onChatInputChange,
  onSendChat,
  onDeleteChatMessage,
  onClearChatRoom,
}: GlobalChatPanelProps) {
  return (
    <section className="card">
      <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
        <h3 style={{ margin: 0 }} className="gold">
          {t(lang, "chatTitle")}
        </h3>
        <div className="controls-row">
          <button className={`btn ${chatRoom === "global" ? "btn-primary" : ""}`} onClick={() => onChatRoomChange("global")}>
            {t(lang, "roomGlobal")}
          </button>
          {chatRoom !== "global" && <span className="badge badge-gold">Room: {chatRoom}</span>}
          {canModerate && (
            <button className="btn btn-danger" onClick={() => onClearChatRoom(chatRoom)}>
              {t(lang, "clearRoomBtn")}
            </button>
          )}
        </div>
      </div>

      <div className="chat-box" ref={chatBoxRef}>
        {messages.map((m) => {
          const sender = profiles[m.sender_id];
          const linkCheck = checkSuspiciousLinks(m.body);
          const canDel = session?.user?.id === m.sender_id || canModerate;
          return (
            <div key={m.id} className="chat-msg">
              <div className="controls-row" style={{ justifyContent: "space-between" }}>
                <span>
                  <strong>
                    <StyledUserName name={sender?.display_name || "Member"} profile={sender} lang={lang} showTitle />
                  </strong>{" "}
                  {sender?.desktop_verified && <span className="badge badge-hot">✅ App</span>}{" "}
                  {sender?.roblox_verified && <span className="badge badge-gold">{sender.roblox_username}</span>}
                </span>
                <span className="controls-row" style={{ gap: 6 }}>
                  <span className="muted">{new Date(m.created_at).toLocaleTimeString()}</span>
                  {canDel && (
                    <button
                      type="button"
                      className="btn btn-danger"
                      style={{ padding: "2px 7px", fontSize: "0.75rem" }}
                      onClick={() => onDeleteChatMessage(m.id)}
                      title={t(lang, "deleteMsgBtn")}
                    >
                      {t(lang, "deleteMsgBtn")}
                    </button>
                  )}
                </span>
              </div>
              <div style={{ marginTop: 4 }}>{m.body}</div>
              {linkCheck.suspiciousDomains.length > 0 && (
                <div className="red" style={{ marginTop: 4, fontSize: "0.82rem" }}>
                  {t(lang, "phishingWarn")}
                </div>
              )}
            </div>
          );
        })}
        {messages.length === 0 && <div className="muted">No messages in this room yet.</div>}
      </div>

      {session && !banState.banned ? (
        <form onSubmit={onSendChat} className="controls-row" style={{ marginTop: 10 }}>
          <input
            className="input"
            style={{ flex: 1 }}
            placeholder={t(lang, "chatPh")}
            value={chatInput}
            onChange={(e) => onChatInputChange(e.target.value)}
          />
          <button className="btn btn-primary" type="submit">
            {t(lang, "sendBtn")}
          </button>
        </form>
      ) : (
        <div className="banner-info" style={{ marginTop: 10 }}>
          {t(lang, "needLoginMsg")}
        </div>
      )}
    </section>
  );
}
