import { FormEvent, useEffect, useState } from "react";
import { validateUserTextForScamLinks } from "../lib/antiScam";
import { t } from "../lib/i18n";
import { Lang } from "../lib/types";

export function RateTraderModal({
  isOpen,
  onClose,
  targetUserId,
  targetName,
  listingId,
  lang,
  onSubmitReview,
}: {
  isOpen: boolean;
  onClose: () => void;
  targetUserId: string | null;
  targetName: string;
  listingId: number | null;
  lang: Lang;
  onSubmitReview: (params: {
    sellerId: string;
    listingId: number | null;
    rating: number;
    comment: string;
  }) => Promise<{ ok: boolean; error?: string }>;
}) {
  const [rating, setRating] = useState(5);
  const [comment, setComment] = useState("");
  const [errorMsg, setErrorMsg] = useState("");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    setRating(5);
    setComment("");
    setErrorMsg("");
  }, [isOpen, targetUserId, listingId]);

  if (!isOpen || !targetUserId) return null;

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!targetUserId) return;
    setErrorMsg("");

    const linkCheck = validateUserTextForScamLinks(comment);
    if (!linkCheck.safe) {
      setErrorMsg(
        lang === "ar"
          ? `⚠️ ممنوع نشر روابط خارجية (${linkCheck.blockedDomains.join(", ")}).`
          : `⚠️ ${linkCheck.reason}`
      );
      return;
    }

    setSubmitting(true);
    try {
      const res = await onSubmitReview({
        sellerId: targetUserId,
        listingId,
        rating,
        comment,
      });
      if (!res.ok) {
        setErrorMsg(res.error || "Failed to submit review.");
        return;
      }
      onClose();
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div
      className="cmd-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="picker-modal" style={{ width: "min(440px, 94vw)" }} dir={lang === "ar" ? "rtl" : "ltr"}>
        <div className="picker-head">
          <strong className="gold">
            ⭐ {t(lang, "rateTraderTitle")}: {targetName}
          </strong>
          <button
            type="button"
            className="btn"
            style={{ padding: "3px 9px", fontSize: "0.78rem" }}
            onClick={onClose}
          >
            ✕
          </button>
        </div>

        <form onSubmit={handleSubmit} style={{ padding: 14, display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="controls-row" style={{ justifyContent: "center", gap: 8 }}>
            {[1, 2, 3, 4, 5].map((star) => (
              <button
                key={star}
                type="button"
                className={`btn ${star <= rating ? "btn-primary" : ""}`}
                style={{ fontSize: "1.1rem", padding: "6px 12px" }}
                onClick={() => setRating(star)}
              >
                {star <= rating ? "★" : "☆"}
              </button>
            ))}
          </div>

          <textarea
            className="input"
            rows={2}
            maxLength={240}
            placeholder={t(lang, "rateCommentPh")}
            value={comment}
            onChange={(e) => setComment(e.target.value)}
          />

          {errorMsg && <div className="banner-ban">{errorMsg}</div>}

          <div className="controls-row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn" onClick={onClose}>
              {t(lang, "cancelBtn")}
            </button>
            <button type="submit" className="btn btn-green" disabled={submitting}>
              {submitting ? "..." : `⭐ ${t(lang, "submitReviewBtn")}`}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
