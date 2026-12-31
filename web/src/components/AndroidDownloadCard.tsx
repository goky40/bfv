import { useEffect, useState } from "react";
import { Lang } from "../lib/types";

interface AndroidReleaseMeta {
  versionName: string;
  versionCode: number;
  fileName: string;
  downloadUrl: string;
  sizeBytes: number;
  sha256: string;
  updatedAt: string;
  minAndroid: string;
}

const DEFAULT_META: AndroidReleaseMeta = {
  versionName: "1.3.5-arabic-ui",
  versionCode: 14,
  fileName: "BFV-Hub-Android-v1.3.5.apk",
  downloadUrl: "./downloads/bfv-android.apk",
  sizeBytes: 6_893_309,
  sha256: "",
  updatedAt: "2026-12-31",
  minAndroid: "Android 8.0+",
};

export function AndroidDownloadCard({ lang }: { lang: Lang }) {
  const isAr = lang === "ar";
  const [meta, setMeta] = useState<AndroidReleaseMeta>(DEFAULT_META);
  const [showDetails, setShowDetails] = useState(false);

  useEffect(() => {
    let active = true;
    fetch("./downloads/android.json", { cache: "no-cache" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: Partial<AndroidReleaseMeta> | null) => {
        if (!active || !data || !data.versionName) return;
        setMeta({
          versionName: data.versionName,
          versionCode: Number(data.versionCode || DEFAULT_META.versionCode),
          fileName: data.fileName || DEFAULT_META.fileName,
          downloadUrl: data.downloadUrl || DEFAULT_META.downloadUrl,
          sizeBytes: Number(data.sizeBytes || DEFAULT_META.sizeBytes),
          sha256: data.sha256 || "",
          updatedAt: data.updatedAt || DEFAULT_META.updatedAt,
          minAndroid: data.minAndroid || DEFAULT_META.minAndroid,
        });
      })
      .catch(() => {
        // Keep safe defaults when android.json is unavailable (e.g. local dev).
      });
    return () => {
      active = false;
    };
  }, []);

  const sizeMb = (meta.sizeBytes / (1024 * 1024)).toFixed(2);

  return (
    <section className="android-dl-card" aria-label={isAr ? "تحميل تطبيق الأندرويد" : "Download Android App"}>
      <div className="android-dl-main">
        <div className="android-dl-info">
          <div className="android-dl-title-row">
            <span className="android-dl-icon" aria-hidden="true">📱</span>
            <strong>{isAr ? "تطبيق الأندرويد (APK)" : "Android Overlay App (APK)"}</strong>
            <span className="badge badge-gold">v{meta.versionName}</span>
            <span className="badge badge-neutral">{sizeMb} MB</span>
          </div>
          <div className="muted android-dl-sub">
            {isAr
              ? "واجهة عربي / إنجليزي • 1,374+ سعر حي (Blox Fruits • MM2 • Adopt Me) • فقاعة وأوفرلاي فوق Roblox • شنط معزولة لكل لعبة."
              : "Arabic / English UI • 1,374+ live prices (Blox Fruits • MM2 • Adopt Me) • Floating overlay over Roblox • Isolated per-game bags."}
          </div>
        </div>
        <div className="android-dl-actions">
          <a
            href={meta.downloadUrl}
            download={meta.fileName}
            className="btn btn-primary android-dl-btn"
          >
            ⬇ {isAr ? "تحميل APK مباشر" : "Download APK"}
          </a>
          <button
            type="button"
            className="btn"
            onClick={() => setShowDetails((prev) => !prev)}
          >
            {showDetails ? (isAr ? "إخفاء التفاصيل" : "Hide info") : isAr ? "طريقة التثبيت" : "Install info"}
          </button>
        </div>
      </div>

      {showDetails && (
        <div className="android-dl-details muted">
          <div>
            <strong>{isAr ? "التوافق:" : "Compatibility:"}</strong> {meta.minAndroid} •{" "}
            {isAr ? "تحديث:" : "Updated:"} {meta.updatedAt}
          </div>
          <div>
            {isAr
              ? "1) ثبّت ملف الـ APK (اسمح بالتثبيت من المتصفح إذا طُلب). 2) فعّل صلاحية «الظهور فوق التطبيقات الأخرى» للفقاعة العائمة. 3) اضغط Live Scan داخل التطبيق ثم افتح Roblox."
              : "1) Install the APK (allow installing unknown apps from browser if prompted). 2) Grant 'Display over other apps' for the floating bubble. 3) Tap Live Scan, then open Roblox."}
          </div>
          {meta.sha256 && (
            <div className="android-dl-hash">
              <strong>SHA-256:</strong> <code>{meta.sha256}</code>
            </div>
          )}
        </div>
      )}
    </section>
  );
}
