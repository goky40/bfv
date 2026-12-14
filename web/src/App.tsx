import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Session } from "@supabase/supabase-js";
import {
  AdminMemberRow,
  AppReleaseRow,
  BagEntry,
  BagSnapshotRow,
  CatalogItem,
  ChatMessageRow,
  DeviceEntry,
  FriendshipRow,
  Lang,
  MarketListingRow,
  NotificationRow,
  ProfileRow,
  ScamReportRow,
  ScammerBlacklistRow,
} from "./lib/types";
import {
  checkSuspiciousLinks,
  computeBeliCheck,
  computeCashValuation,
  evaluateListingForMyBag,
  formatValue,
  itemValueForMode,
  trendColorClass,
} from "./lib/bfvMath";
import { t } from "./lib/i18n";
import { callHubApi, detectPlatformMeta, getBrowserSoftSignal, supabase } from "./lib/supabase";

type TabId = "catalog" | "sellers" | "bags" | "chat" | "safety" | "admin";

function FruitIcon({
  slug,
  name,
  iconUrl,
  size = 24,
}: {
  slug: string;
  name?: string;
  iconUrl?: string;
  size?: number;
}) {
  const src = iconUrl && iconUrl.trim() ? iconUrl.trim() : `./icons/${slug}.png?v=2`;
  return (
    <img
      src={src}
      alt={name || slug}
      width={size}
      height={size}
      loading="lazy"
      style={{ borderRadius: 5, objectFit: "cover", verticalAlign: "middle", flexShrink: 0 }}
      onError={(e) => {
        (e.currentTarget as HTMLImageElement).style.display = "none";
      }}
    />
  );
}

function RoleCrown({ role, lang }: { role?: string; lang: Lang }) {
  if (role !== "admin" && role !== "mod") return null;
  const isAdm = role === "admin";
  const label = t(lang, isAdm ? "roleAdmin" : "roleMod");
  return (
    <img
      src={isAdm ? "./badges/crown_admin.png" : "./badges/crown_mod.png"}
      alt={label}
      title={label}
      width={18}
      height={18}
      style={{ verticalAlign: "middle", marginInlineEnd: 4, imageRendering: "pixelated", flexShrink: 0 }}
    />
  );
}

export default function App() {
  const [lang, setLang] = useState<Lang>("en");
  const [activeTab, setActiveTab] = useState<TabId>("catalog");

  const [session, setSession] = useState<Session | null>(null);
  const [myProfile, setMyProfile] = useState<ProfileRow | null>(null);
  const [isAdmin, setIsAdmin] = useState(false);
  const [isAdminDevice, setIsAdminDevice] = useState(false);
  const [adminMembers, setAdminMembers] = useState<AdminMemberRow[]>([]);
  const [banState, setBanState] = useState<{ banned: boolean; reason: string }>({ banned: false, reason: "" });
  const [onlineCount, setOnlineCount] = useState<number>(1);
  const [deviceCode, setDeviceCode] = useState<string>("");
  const [emailNormalized, setEmailNormalized] = useState<string>("");
  const [myDevices, setMyDevices] = useState<DeviceEntry[]>([]);
  const [latestRelease, setLatestRelease] = useState<AppReleaseRow | null>(null);

  // Admin Wallet State
  const [walletTargetUid, setWalletTargetUid] = useState<string>("");
  const [walletDeltaEgp, setWalletDeltaEgp] = useState<string>("0");
  const [walletDeltaUsdt, setWalletDeltaUsdt] = useState<string>("0");
  const [walletNote, setWalletNote] = useState<string>("");

  // Admin Catalog Editor State
  const [editCatSlug, setEditCatSlug] = useState<string>("kitsune");
  const [editCatPhys, setEditCatPhys] = useState<string>("0");
  const [editCatPerm, setEditCatPerm] = useState<string>("0");
  const [editCatDemand, setEditCatDemand] = useState<string>("8");
  const [editCatTrend, setEditCatTrend] = useState<string>("Stable");
  const [editCatIconUrl, setEditCatIconUrl] = useState<string>("");

  const isMod = myProfile?.site_role === "mod";
  const canModerate = (isAdmin && isAdminDevice) || isMod;

  const [catalog, setCatalog] = useState<CatalogItem[]>([]);
  const [profiles, setProfiles] = useState<Record<string, ProfileRow>>({});
  const [bags, setBags] = useState<BagSnapshotRow[]>([]);
  const [listings, setListings] = useState<MarketListingRow[]>([]);
  const [messages, setMessages] = useState<ChatMessageRow[]>([]);
  const [blacklist, setBlacklist] = useState<ScammerBlacklistRow[]>([]);
  const [reports, setReports] = useState<ScamReportRow[]>([]);

  const [anchorEgp, setAnchorEgp] = useState<number>(95);
  const [usdtEgp, setUsdtEgp] = useState<number>(55);
  const [statusNotice, setStatusNotice] = useState<string>("");

  // Catalog filters
  const [catQuery, setCatQuery] = useState("");
  const [catFilter, setCatFilter] = useState("ALL");
  const [priceMode, setPriceMode] = useState<"physical" | "perm">("physical");

  // Sellers filters & offer creator
  const [sellerFruitFilter, setSellerFruitFilter] = useState("");
  const [onlyCanDoNow, setOnlyCanDoNow] = useState(false);
  const [onlyDesktopSynced, setOnlyDesktopSynced] = useState(false);
  const [onlyRobloxVerified, setOnlyRobloxVerified] = useState(false);
  const [onlyCashSellers, setOnlyCashSellers] = useState(false);

  const [newOfferType, setNewOfferType] = useState<"trade" | "cash_sell" | "cash_buy">("trade");
  const [newOfferSource, setNewOfferSource] = useState<"bag" | "catalog">("bag");
  const [newOfferSlug, setNewOfferSlug] = useState("kitsune");
  const [newOfferQty, setNewOfferQty] = useState<number>(1);
  const [newOfferBundle, setNewOfferBundle] = useState<Array<{ slug: string; qty: number }>>([]);
  const [newOfferPricing, setNewOfferPricing] = useState<"site" | "custom">("site");
  const [newWantSlug, setNewWantSlug] = useState("yeti");
  const [newCashEgp, setNewCashEgp] = useState<string>("");
  const [newOfferNotes, setNewOfferNotes] = useState("");

  // Bag & Desktop Bridge + Roblox Verification
  const [syncTokenOut, setSyncTokenOut] = useState("");
  const [manualBagSlug, setManualBagSlug] = useState("dough");
  const [manualBagQty, setManualBagQty] = useState(1);
  const [rbxUsernameInput, setRbxUsernameInput] = useState("");
  const [rbxVerifyState, setRbxVerifyState] = useState<{ uid: string; name: string; code: string } | null>(null);

  // Chat state
  const [chatRoom, setChatRoom] = useState("global");
  const [chatInput, setChatInput] = useState("");
  const [lastChatSentAt, setLastChatSentAt] = useState(0);
  const [friendships, setFriendships] = useState<FriendshipRow[]>([]);
  const [friendSearch, setFriendSearch] = useState("");
  const [notifications, setNotifications] = useState<NotificationRow[]>([]);
  const [notifOpen, setNotifOpen] = useState(false);
  const [toastNotif, setToastNotif] = useState<NotificationRow | null>(null);
  const [onlineUserIds, setOnlineUserIds] = useState<string[]>([]);
  const [messengerOpen, setMessengerOpen] = useState(false);
  const [activeDmUid, setActiveDmUid] = useState<string | null>(null);
  const [dmMinimized, setDmMinimized] = useState(false);
  const [dmMessages, setDmMessages] = useState<ChatMessageRow[]>([]);
  const [dmInput, setDmInput] = useState("");
  const chatBoxRef = useRef<HTMLDivElement | null>(null);
  const dmBoxRef = useRef<HTMLDivElement | null>(null);
  const dmInputRef = useRef<HTMLInputElement | null>(null);

  // Admin Broadcast & Chat Filter State
  const [broadcastTargetUid, setBroadcastTargetUid] = useState<string>("");
  const [broadcastTitle, setBroadcastTitle] = useState<string>("");
  const [broadcastBody, setBroadcastBody] = useState<string>("");
  const [autoDeleteLinks, setAutoDeleteLinks] = useState(true);
  const [allowRobloxLinks, setAllowRobloxLinks] = useState(false);
  const [autoDeleteProfanity, setAutoDeleteProfanity] = useState(true);
  const [blockedWordsInput, setBlockedWordsInput] = useState("");

  // Safety & Scam Report state
  const [lookupInput, setLookupInput] = useState("");
  const [lookupResult, setLookupResult] = useState<string | null>(null);
  const [reportAccusedId, setReportAccusedId] = useState("");
  const [reportReason, setReportReason] = useState("Fake Value / Bait Switch");
  const [reportDetails, setReportDetails] = useState("");
  const [reportEvidenceUrl, setReportEvidenceUrl] = useState("");

  const catalogMap = useMemo(() => {
    const m = new Map<string, CatalogItem>();
    for (const c of catalog) m.set(c.slug, c);
    return m;
  }, [catalog]);

  const kitsuneBfv = useMemo(() => catalogMap.get("kitsune")?.physical_value ?? 480_000_000, [catalogMap]);

  const myBag = useMemo(
    () => (session?.user?.id ? bags.find((b) => b.user_id === session.user.id) ?? null : null),
    [bags, session]
  );

  const myBagCounts = useMemo(() => {
    const m = new Map<string, number>();
    for (const entry of myBag?.items_json ?? []) {
      m.set(entry.slug, (m.get(entry.slug) ?? 0) + Math.max(1, entry.qty));
    }
    return m;
  }, [myBag]);

  // Stock owners count per slug across all non-banned synced bags
  const fruitHolderStats = useMemo(() => {
    const stats = new Map<string, { owners: number; totalUnits: number }>();
    for (const b of bags) {
      for (const item of b.items_json ?? []) {
        if ((item.qty || 0) <= 0) continue;
        const cur = stats.get(item.slug) ?? { owners: 0, totalUnits: 0 };
        cur.owners += 1;
        cur.totalUnits += item.qty;
        stats.set(item.slug, cur);
      }
    }
    return stats;
  }, [bags]);

  async function loadPublicData(activeSession: Session | null = session) {
    const [{ data: catRows }, { data: profRows }, { data: bagRows }, { data: listRows }, { data: blRows }, { data: relRows }, { data: siteRow }] =
      await Promise.all([
        supabase.from("catalog_items").select("*").order("physical_value", { ascending: false }),
        supabase.from("profiles").select("*").order("trust_score", { ascending: false }),
        supabase.from("bag_snapshots").select("*").order("synced_at", { ascending: false }),
        supabase.from("market_listings").select("*").eq("status", "active").order("created_at", { ascending: false }),
        supabase.from("scammer_blacklist").select("*").order("banned_at", { ascending: false }),
        supabase.from("app_releases").select("*").eq("is_latest", true).limit(1),
        supabase.from("site_settings").select("*").eq("id", 1).maybeSingle(),
      ]);

    if (relRows?.[0]) setLatestRelease(relRows[0] as AppReleaseRow);
    if (siteRow) {
      const sr = siteRow as Record<string, unknown>;
      setAnchorEgp(Number(sr.anchor_price_egp ?? 95));
      setUsdtEgp(Number(sr.usdt_to_egp ?? 55));
      if (sr.auto_delete_links !== undefined) setAutoDeleteLinks(Boolean(sr.auto_delete_links));
      if (sr.allow_roblox_links !== undefined) setAllowRobloxLinks(Boolean(sr.allow_roblox_links));
      if (sr.auto_delete_profanity !== undefined) setAutoDeleteProfanity(Boolean(sr.auto_delete_profanity));
      if (Array.isArray(sr.blocked_words)) setBlockedWordsInput((sr.blocked_words as string[]).join(", "));
    }

    if (catRows) setCatalog(catRows as CatalogItem[]);
    if (profRows) {
      const map: Record<string, ProfileRow> = {};
      for (const p of profRows as ProfileRow[]) map[p.id] = p;
      setProfiles(map);
      if (activeSession?.user?.id && map[activeSession.user.id]) {
        setMyProfile(map[activeSession.user.id]);
      }
    }
    if (bagRows) setBags(bagRows as BagSnapshotRow[]);
    if (listRows) setListings(listRows as MarketListingRow[]);
    if (blRows) setBlacklist(blRows as ScammerBlacklistRow[]);

    if (activeSession?.user) {
      const [{ data: repRows }, { data: frRows }, { data: notifRows }] = await Promise.all([
        supabase.from("scam_reports").select("*").order("created_at", { ascending: false }),
        supabase.from("friendships").select("*").order("updated_at", { ascending: false }),
        supabase.from("notifications").select("*").order("created_at", { ascending: false }).limit(40),
      ]);
      if (repRows) setReports(repRows as ScamReportRow[]);
      if (frRows) setFriendships(frRows as FriendshipRow[]);
      if (notifRows) setNotifications(notifRows as NotificationRow[]);
    } else {
      setFriendships([]);
      setNotifications([]);
    }
  }

  async function loadChatMessages(roomKey: string) {
    const { data } = await supabase
      .from("chat_messages")
      .select("*")
      .eq("room_key", roomKey)
      .order("created_at", { ascending: true })
      .limit(80);
    if (data) setMessages(data as ChatMessageRow[]);
  }

  async function loadAdminMembers(sess: Session | null) {
    if (!sess) return;
    try {
      const fp = await getBrowserSoftSignal();
      const res = await callHubApi<{ ok: boolean; members: AdminMemberRow[] }>(
        "admin_list_members",
        { web_fp: fp },
        sess
      );
      if (Array.isArray(res.members)) setAdminMembers(res.members);
    } catch {
      // Not an admin device
    }
  }

  async function runBanAndSessionCheck(sess: Session | null) {
    if (!sess) {
      setMyProfile(null);
      setIsAdmin(false);
      setIsAdminDevice(false);
      setAdminMembers([]);
      setDeviceCode("");
      setEmailNormalized("");
      setMyDevices([]);
      setBanState({ banned: false, reason: "" });
      return;
    }
    try {
      const fp = await getBrowserSoftSignal();
      const meta = detectPlatformMeta();
      const res = await callHubApi<{
        allowed: boolean;
        banned: boolean;
        ban_reason: string;
        is_admin: boolean;
        is_admin_device?: boolean;
        device_code?: string;
        email_normalized?: string;
        devices?: DeviceEntry[];
        profile: ProfileRow | null;
      }>("check_session", { web_fp: fp, device_label: meta.device_label, platform_kind: meta.platform_kind }, sess);
      const adm = Boolean(res.is_admin);
      const admDev = Boolean(res.is_admin_device);
      setIsAdmin(adm);
      setIsAdminDevice(admDev);
      if (adm && admDev) {
        loadAdminMembers(sess);
      }
      setDeviceCode(String(res.device_code || ""));
      setEmailNormalized(String(res.email_normalized || sess.user.email || ""));
      setMyDevices(Array.isArray(res.devices) ? res.devices : []);
      if (res.banned || !res.allowed) {
        setBanState({ banned: true, reason: res.ban_reason || "Account/device suspended" });
      } else {
        setBanState({ banned: false, reason: "" });
      }
      if (res.profile) setMyProfile(res.profile);

      // If opened from BFV Desktop App (?desktop_port=...), auto-link via local callback
      const params = new URLSearchParams(window.location.search);
      const dPort = Number(params.get("desktop_port") || "0");
      if (dPort >= 1024 && dPort <= 65535 && res.allowed && !res.banned) {
        try {
          const tokRes = await callHubApi<{ ok: boolean; sync_token: string }>("generate_sync_token", {}, sess);
          if (tokRes.sync_token) {
            setSyncTokenOut(tokRes.sync_token);
            await fetch(`http://127.0.0.1:${dPort}/callback`, {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                sync_token: tokRes.sync_token,
                email: String(res.email_normalized || sess.user.email || ""),
                device_code: String(res.device_code || ""),
              }),
            });
            setStatusNotice(
              lang === "ar"
                ? "✓ تم ربط برنامج الويندوز بحساب Gmail الخاص بك تلقائياً!"
                : "✓ Linked BFV Windows App to your Gmail automatically!"
            );
            window.history.replaceState({}, "", window.location.pathname);
          }
        } catch {
          setActiveTab("bags");
        }
      }
    } catch {
      // Fallback: check profile directly via RLS
    }
  }

  useEffect(() => {
    supabase.auth.getSession().then(({ data }) => {
      const s = data.session ?? null;
      setSession(s);
      runBanAndSessionCheck(s);
      loadPublicData(s);
    });

    const { data: sub } = supabase.auth.onAuthStateChange((_evt, newSess) => {
      setSession(newSess);
      runBanAndSessionCheck(newSess);
      loadPublicData(newSess);
    });
    return () => sub.subscription.unsubscribe();
  }, []);

  useEffect(() => {
    loadChatMessages(chatRoom);
    const ch = supabase
      .channel(`bfv-chat-${chatRoom}`)
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "chat_messages", filter: `room_key=eq.${chatRoom}` },
        (payload) => {
          setMessages((prev) => [...prev.slice(-79), payload.new as ChatMessageRow]);
        }
      )
      .on(
        "postgres_changes",
        { event: "DELETE", schema: "public", table: "chat_messages" },
        (payload) => {
          const oldId = (payload.old as { id?: number } | null)?.id;
          if (oldId) setMessages((prev) => prev.filter((m) => m.id !== oldId));
        }
      )
      .subscribe();
    return () => {
      supabase.removeChannel(ch);
    };
  }, [chatRoom]);

  const activeDmRoomKey = useMemo(
    () => (session?.user?.id && activeDmUid ? dmRoomKey(session.user.id, activeDmUid) : ""),
    [session?.user?.id, activeDmUid]
  );

  useEffect(() => {
    if (!activeDmRoomKey || !session?.user?.id) {
      setDmMessages([]);
      return;
    }
    supabase
      .from("chat_messages")
      .select("*")
      .eq("room_key", activeDmRoomKey)
      .order("created_at", { ascending: true })
      .limit(80)
      .then(({ data }) => {
        if (data) setDmMessages(data as ChatMessageRow[]);
      });
    supabase.rpc("bfv_mark_dm_read", { p_room_key: activeDmRoomKey }).then(() => {
      setNotifications((prev) => prev.map((n) => (n.room_key === activeDmRoomKey ? { ...n, is_read: true } : n)));
    });
    const ch = supabase
      .channel(`bfv-dm-${activeDmRoomKey}`)
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "chat_messages", filter: `room_key=eq.${activeDmRoomKey}` },
        (payload) => {
          const msg = payload.new as ChatMessageRow;
          setDmMessages((prev) => [...prev.filter((m) => m.id !== msg.id).slice(-79), msg]);
          if (msg.sender_id !== session.user.id) {
            supabase.rpc("bfv_mark_dm_read", { p_room_key: activeDmRoomKey });
          }
        }
      )
      .on(
        "postgres_changes",
        { event: "UPDATE", schema: "public", table: "chat_messages", filter: `room_key=eq.${activeDmRoomKey}` },
        (payload) => {
          const updated = payload.new as ChatMessageRow;
          setDmMessages((prev) => prev.map((m) => (m.id === updated.id ? updated : m)));
        }
      )
      .on(
        "postgres_changes",
        { event: "DELETE", schema: "public", table: "chat_messages" },
        (payload) => {
          const oldId = (payload.old as { id?: number } | null)?.id;
          if (oldId) setDmMessages((prev) => prev.filter((m) => m.id !== oldId));
        }
      )
      .subscribe();
    return () => {
      supabase.removeChannel(ch);
    };
  }, [activeDmRoomKey, session?.user?.id]);

  useEffect(() => {
    if (chatBoxRef.current) {
      chatBoxRef.current.scrollTop = chatBoxRef.current.scrollHeight;
    }
  }, [messages.length, chatRoom]);

  useEffect(() => {
    if (dmBoxRef.current) {
      dmBoxRef.current.scrollTop = dmBoxRef.current.scrollHeight;
    }
  }, [dmMessages.length, activeDmUid, dmMinimized]);

  useEffect(() => {
    const ch = supabase
      .channel("bfv-market-live")
      .on("postgres_changes", { event: "*", schema: "public", table: "market_listings" }, () => {
        loadPublicData(session);
      })
      .on("postgres_changes", { event: "*", schema: "public", table: "bag_snapshots" }, () => {
        loadPublicData(session);
      })
      .subscribe();
    return () => {
      supabase.removeChannel(ch);
    };
  }, [session]);

  useEffect(() => {
    if (!toastNotif) return;
    const tid = window.setTimeout(() => setToastNotif(null), 8000);
    return () => window.clearTimeout(tid);
  }, [toastNotif]);

  useEffect(() => {
    const uid = session?.user?.id;
    if (!uid) return;
    const ch = supabase
      .channel(`bfv-notif-${uid}`)
      .on(
        "postgres_changes",
        { event: "INSERT", schema: "public", table: "notifications", filter: `recipient_id=eq.${uid}` },
        (payload) => {
          const n = payload.new as NotificationRow;
          setNotifications((prev) => [n, ...prev.filter((x) => x.id !== n.id)].slice(0, 40));
          setToastNotif(n);
          setStatusNotice(`🔔 ${n.title}: ${n.body}`);
        }
      )
      .on("postgres_changes", { event: "*", schema: "public", table: "friendships" }, () => {
        loadPublicData(session);
      })
      .subscribe();
    const pollId = window.setInterval(() => {
      loadPublicData(session);
    }, 15000);
    return () => {
      window.clearInterval(pollId);
      supabase.removeChannel(ch);
    };
  }, [session?.user?.id]);

  useEffect(() => {
    const presenceKey = session?.user?.id || `guest_${Math.random().toString(36).slice(2, 8)}`;
    const pch = supabase.channel("bfv-online-presence", {
      config: { presence: { key: presenceKey } },
    });
    pch
      .on("presence", { event: "sync" }, () => {
        const state = pch.presenceState();
        const keys = Object.keys(state);
        setOnlineCount(Math.max(1, keys.length));
        setOnlineUserIds(keys);
      })
      .subscribe(async (status) => {
        if (status === "SUBSCRIBED") {
          await pch.track({ online_at: new Date().toISOString() });
        }
      });
    return () => {
      supabase.removeChannel(pch);
    };
  }, [session?.user?.id]);

  async function handleGoogleLogin() {
    setStatusNotice("");
    const redirectTo = window.location.origin + window.location.pathname;
    const { error } = await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo },
    });
    if (error) setStatusNotice(error.message);
  }

  async function handleLogout() {
    await supabase.auth.signOut();
    setSession(null);
    setMyProfile(null);
    setIsAdmin(false);
    setBanState({ banned: false, reason: "" });
  }

  const filteredCatalog = useMemo(() => {
    const q = catQuery.trim().toLowerCase();
    return catalog.filter((it) => {
      if (catFilter !== "ALL" && it.category !== catFilter) return false;
      if (!q) return true;
      return (
        it.name.toLowerCase().includes(q) ||
        it.slug.toLowerCase().includes(q) ||
        (it.arabic_name || "").toLowerCase().includes(q)
      );
    });
  }, [catalog, catQuery, catFilter]);

  const filteredListings = useMemo(() => {
    const fq = sellerFruitFilter.trim().toLowerCase();
    return listings.filter((l) => {
      const seller = profiles[l.seller_id];
      if (!seller || seller.is_banned) return false;
      if (onlyDesktopSynced && !seller.desktop_verified) return false;
      if (onlyRobloxVerified && !seller.roblox_verified) return false;
      if (onlyCashSellers && l.listing_type === "trade") return false;
      if (onlyCanDoNow) {
        const ev = evaluateListingForMyBag(l, myBagCounts);
        if (ev.status !== "CAN_DO_NOW") return false;
      }
      if (fq) {
        const hitOffer = (l.offering_json ?? []).some(
          (i) => i.name.toLowerCase().includes(fq) || i.slug.toLowerCase().includes(fq)
        );
        const hitWant = (l.wanting_json ?? []).some(
          (i) => i.name.toLowerCase().includes(fq) || i.slug.toLowerCase().includes(fq)
        );
        const hitSeller = seller.display_name.toLowerCase().includes(fq) || seller.roblox_username.toLowerCase().includes(fq);
        if (!hitOffer && !hitWant && !hitSeller) return false;
      }
      return true;
    });
  }, [listings, profiles, sellerFruitFilter, onlyCanDoNow, onlyDesktopSynced, onlyRobloxVerified, onlyCashSellers, myBagCounts]);

  async function handleCreateListing(e: FormEvent) {
    e.preventDefault();
    if (!session?.user || banState.banned) return;
    const rawItems =
      newOfferBundle.length > 0
        ? newOfferBundle
        : [{ slug: newOfferSlug, qty: Math.max(1, Number(newOfferQty) || 1) }];

    const offeringArr: BagEntry[] = [];
    let offeringBfvTotal = 0;
    for (const entry of rawItems) {
      const catIt = catalogMap.get(entry.slug);
      if (!catIt) continue;
      const q = Math.max(1, Math.min(99, Number(entry.qty) || 1));
      offeringArr.push({ slug: catIt.slug, name: catIt.name, qty: q, unit_bfv: catIt.physical_value });
      offeringBfvTotal += catIt.physical_value * q;
    }
    if (offeringArr.length === 0) return;

    const wantItem = catalogMap.get(newWantSlug);
    const wantingArr: BagEntry[] =
      newOfferType === "trade" && wantItem
        ? [{ slug: wantItem.slug, name: wantItem.name, qty: 1, unit_bfv: wantItem.physical_value }]
        : [];
    const beliRes =
      newOfferType === "trade" ? computeBeliCheck(offeringArr, wantingArr, catalogMap, "physical") : { beliOk: true };

    const fairCash = computeCashValuation(offeringBfvTotal, kitsuneBfv, anchorEgp, usdtEgp);
    let egpVal: number | null = null;
    let usdtVal: number | null = null;
    if (newOfferType !== "trade") {
      if (newOfferPricing === "site") {
        egpVal = Number(fairCash.fairEgp.toFixed(1));
        usdtVal = Number(fairCash.fairUsdt.toFixed(2));
      } else {
        egpVal = newCashEgp ? Number(newCashEgp) : null;
        usdtVal = egpVal && usdtEgp > 0 ? Number((egpVal / usdtEgp).toFixed(2)) : null;
      }
    }

    await supabase.from("profiles").update({ is_seller: true }).eq("id", session.user.id);
    const { error } = await supabase.from("market_listings").insert({
      seller_id: session.user.id,
      listing_type: newOfferType,
      mode: "physical",
      offering_json: offeringArr,
      wanting_json: wantingArr,
      offering_bfv: offeringBfvTotal,
      wanting_bfv: wantItem ? wantItem.physical_value : 0,
      cash_price_egp: egpVal,
      cash_price_usdt: usdtVal,
      beli_ok: beliRes.beliOk,
      notes: newOfferNotes.trim().slice(0, 240),
    });
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setNewOfferBundle([]);
    setNewOfferQty(1);
    setNewOfferNotes("");
    setStatusNotice(lang === "ar" ? "✓ تم نشر عرضك في سوق البائعين!" : "✓ Listing posted to Sellers & Offers!");
    loadPublicData(session);
  }

  async function handleDeleteListing(listingId: number) {
    if (!session?.user) return;
    const { error } = await supabase
      .from("market_listings")
      .delete()
      .eq("id", listingId)
      .eq("seller_id", session.user.id);
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setStatusNotice(lang === "ar" ? "✓ تم حذف العرض." : "✓ Offer deleted.");
    loadPublicData(session);
  }

  async function handleCompleteListing(listingId: number) {
    if (!session?.user) return;
    const { error } = await supabase
      .from("market_listings")
      .update({ status: "completed" })
      .eq("id", listingId)
      .eq("seller_id", session.user.id);
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setStatusNotice(lang === "ar" ? "✓ تم إغلاق العرض كمكتمل." : "✓ Offer marked completed.");
    loadPublicData(session);
  }

  async function handleRemoveManualBagItem(slug: string) {
    if (!session?.user || banState.banned) return;
    const remaining = (myBag?.items_json ?? []).filter((x) => x.slug !== slug);
    let total = 0;
    const units: number[] = [];
    for (const row of remaining) {
      const catIt = catalogMap.get(row.slug);
      const uv = catIt?.physical_value ?? row.unit_bfv ?? 0;
      total += uv * row.qty;
      for (let i = 0; i < Math.min(4, row.qty); i++) units.push(uv);
    }
    units.sort((a, b) => b - a);
    const top4 = units.slice(0, 4).reduce((a, b) => a + b, 0);
    const { error } = await supabase.from("bag_snapshots").upsert({
      user_id: session.user.id,
      items_json: remaining,
      total_bfv: total,
      top4_bfv: top4,
      source: "manual",
      desktop_verified: false,
    });
    if (error) setStatusNotice(error.message);
    else loadPublicData(session);
  }

  async function handleAddManualBagItem(e: FormEvent) {
    e.preventDefault();
    if (!session?.user || banState.banned) return;
    const it = catalogMap.get(manualBagSlug);
    if (!it) return;
    const existing = [...(myBag?.items_json ?? [])];
    const idx = existing.findIndex((x) => x.slug === it.slug);
    if (idx >= 0) existing[idx] = { ...existing[idx], qty: Math.max(1, manualBagQty) };
    else existing.push({ slug: it.slug, name: it.name, category: it.category, qty: Math.max(1, manualBagQty), unit_bfv: it.physical_value });

    let total = 0;
    const units: number[] = [];
    for (const row of existing) {
      const catIt = catalogMap.get(row.slug);
      const uv = catIt?.physical_value ?? row.unit_bfv ?? 0;
      total += uv * row.qty;
      for (let i = 0; i < Math.min(4, row.qty); i++) units.push(uv);
    }
    units.sort((a, b) => b - a);
    const top4 = units.slice(0, 4).reduce((a, b) => a + b, 0);

    const { error } = await supabase.from("bag_snapshots").upsert({
      user_id: session.user.id,
      items_json: existing,
      total_bfv: total,
      top4_bfv: top4,
      source: "manual",
      desktop_verified: false,
    });
    if (error) setStatusNotice(error.message);
    else loadPublicData(session);
  }

  async function handleGenerateSyncToken() {
    if (!session || banState.banned) return;
    try {
      const res = await callHubApi<{ ok: boolean; sync_token: string }>("generate_sync_token", {}, session);
      setSyncTokenOut(res.sync_token);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleStartRobloxVerify() {
    if (!session || !rbxUsernameInput.trim()) return;
    try {
      const res = await callHubApi<{ roblox_user_id: string; roblox_username: string; verify_code: string }>(
        "start_roblox_verify",
        { roblox_username: rbxUsernameInput.trim() },
        session
      );
      setRbxVerifyState({ uid: res.roblox_user_id, name: res.roblox_username, code: res.verify_code });
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleConfirmRobloxVerify() {
    if (!session || !rbxVerifyState) return;
    try {
      await callHubApi(
        "confirm_roblox_verify",
        { roblox_user_id: rbxVerifyState.uid, roblox_username: rbxVerifyState.name },
        session
      );
      setRbxVerifyState(null);
      setStatusNotice(lang === "ar" ? "✓ تم توثيق حساب Roblox وتفعيل شارة البائع!" : "✓ Roblox account verified & Trusted Seller enabled!");
      loadPublicData(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleSendChat(e: FormEvent) {
    e.preventDefault();
    if (!session?.user || banState.banned) return;
    const msg = chatInput.trim();
    if (!msg) return;
    const now = Date.now();
    if (now - lastChatSentAt < 2500) {
      setStatusNotice(lang === "ar" ? "انتظر ثانيتين بين الرسائل" : "Slow down (2.5s cooldown)");
      return;
    }
    const { suspiciousDomains } = checkSuspiciousLinks(msg);
    if (suspiciousDomains.length > 0) {
      setStatusNotice(
        lang === "ar"
          ? `تم منع رابط خارجي غير موثق (${suspiciousDomains.join(", ")}) لحماية الأعضاء.`
          : `Blocked unverified external link (${suspiciousDomains.join(", ")}) for member safety.`
      );
      return;
    }
    const { error } = await supabase.from("chat_messages").insert({
      room_key: chatRoom,
      sender_id: session.user.id,
      body: msg,
    });
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setLastChatSentAt(now);
    setChatInput("");
  }

  function dmRoomKey(u1: string, u2: string): string {
    return u1 < u2 ? `dm:${u1}:${u2}` : `dm:${u2}:${u1}`;
  }

  function getFriendshipWith(otherUid: string): FriendshipRow | undefined {
    const myId = session?.user?.id;
    if (!myId) return undefined;
    return friendships.find(
      (f) =>
        (f.requester_id === myId && f.addressee_id === otherUid) ||
        (f.requester_id === otherUid && f.addressee_id === myId)
    );
  }

  function canMessageUser(other: ProfileRow): boolean {
    const myId = session?.user?.id;
    if (!myId || other.id === myId || other.is_banned) return false;
    const f = getFriendshipWith(other.id);
    if (f?.status === "blocked") return false;
    const pol = other.dm_policy ?? "friends";
    if (pol === "closed") return false;
    if (pol === "everyone") return true;
    return f?.status === "accepted";
  }

  async function handleChangeDmPolicy(policy: "everyone" | "friends" | "closed") {
    if (!session?.user) return;
    const { error } = await supabase
      .from("profiles")
      .update({ dm_policy: policy, updated_at: new Date().toISOString() })
      .eq("id", session.user.id);
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setStatusNotice(`✓ DM privacy set to: ${policy}`);
    loadPublicData(session);
  }

  async function handleFriendAction(targetUid: string, op: "add" | "accept" | "remove") {
    if (!session?.user || banState.banned) return;
    const existing = getFriendshipWith(targetUid);
    if (op === "add") {
      if (existing) return;
      const { data, error } = await supabase
        .from("friendships")
        .insert({
          requester_id: session.user.id,
          addressee_id: targetUid,
          status: "pending",
        })
        .select("*")
        .single();
      if (error) {
        setStatusNotice(error.message);
      } else {
        if (data) setFriendships((prev) => [data as FriendshipRow, ...prev]);
        setStatusNotice(
          lang === "ar"
            ? "⏳ تم إرسال طلب الصداقة — سيظهر لك عند قبوله"
            : "⏳ Friend request sent — waiting for acceptance"
        );
        loadPublicData(session);
      }
      return;
    }
    if (op === "accept" && existing) {
      const { data, error } = await supabase
        .from("friendships")
        .update({ status: "accepted", updated_at: new Date().toISOString() })
        .eq("id", existing.id)
        .select("*")
        .single();
      if (error) {
        setStatusNotice(error.message);
      } else {
        if (data) setFriendships((prev) => prev.map((f) => (f.id === existing.id ? (data as FriendshipRow) : f)));
        setStatusNotice(lang === "ar" ? "✅ تم قبول الصداقة! يمكنكم المراسلة الآن." : "✅ Friend request accepted!");
        loadPublicData(session);
      }
      return;
    }
    if (op === "remove" && existing) {
      const { error } = await supabase.from("friendships").delete().eq("id", existing.id);
      if (error) {
        setStatusNotice(error.message);
      } else {
        setFriendships((prev) => prev.filter((f) => f.id !== existing.id));
        loadPublicData(session);
      }
    }
  }

  function handleOpenDm(otherUid: string) {
    if (!session?.user) return;
    const rk = dmRoomKey(session.user.id, otherUid);
    setActiveDmUid(otherUid);
    setDmMinimized(false);
    setMessengerOpen(false);
    setNotifOpen(false);
    supabase.rpc("bfv_mark_dm_read", { p_room_key: rk }).then(() => {
      setNotifications((prev) => prev.map((n) => (n.room_key === rk ? { ...n, is_read: true } : n)));
    });
    window.setTimeout(() => {
      dmInputRef.current?.focus();
    }, 60);
  }

  async function handleSendDm(e: FormEvent) {
    e.preventDefault();
    if (!session?.user || banState.banned || !activeDmRoomKey) return;
    const msg = dmInput.trim();
    if (!msg) return;
    const { suspiciousDomains } = checkSuspiciousLinks(msg);
    if (suspiciousDomains.length > 0) {
      setStatusNotice(
        lang === "ar"
          ? `تم منع رابط خارجي غير موثق (${suspiciousDomains.join(", ")}) لحماية الأعضاء.`
          : `Blocked unverified external link (${suspiciousDomains.join(", ")}) for member safety.`
      );
      return;
    }
    const { data, error } = await supabase
      .from("chat_messages")
      .insert({
        room_key: activeDmRoomKey,
        sender_id: session.user.id,
        body: msg,
      })
      .select("*")
      .single();
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    if (data) setDmMessages((prev) => [...prev.filter((m) => m.id !== (data as ChatMessageRow).id), data as ChatMessageRow]);
    setDmInput("");
  }

  async function handleDeleteDmMessage(msgId: number) {
    if (!session?.user) return;
    const { error } = await supabase.from("chat_messages").delete().eq("id", msgId);
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setDmMessages((prev) => prev.filter((m) => m.id !== msgId));
  }

  async function handleDeleteChatMessage(msgId: number) {
    if (!session?.user) return;
    const { error } = await supabase.from("chat_messages").delete().eq("id", msgId);
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setMessages((prev) => prev.filter((m) => m.id !== msgId));
  }

  async function handleClearChatRoom(roomKey: string) {
    if (!session?.user || !canModerate) return;
    if (roomKey === "__ALL__" && !window.confirm("Clear ALL chat rooms permanently?")) return;
    const { data, error } = await supabase.rpc("bfv_mod_delete_chat", {
      p_message_id: null,
      p_room_key: roomKey,
    });
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    const deleted = (data as { deleted?: number } | null)?.deleted ?? 0;
    setStatusNotice(`🧹 Deleted ${deleted} message(s).`);
    loadChatMessages(chatRoom);
  }

  async function handleAdminSaveChatFilter(e: FormEvent) {
    e.preventDefault();
    if (!session || !isAdmin || !isAdminDevice) return;
    const words = blockedWordsInput
      .split(",")
      .map((w) => w.trim())
      .filter((w) => w.length >= 2);
    const { error } = await supabase.rpc("bfv_admin_update_chat_settings", {
      p_auto_links: autoDeleteLinks,
      p_allow_roblox: allowRobloxLinks,
      p_auto_profanity: autoDeleteProfanity,
      p_blocked_words: words,
    });
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setStatusNotice("✓ Chat auto-filter settings saved!");
    loadPublicData(session);
  }

  const pendingFriendRequests = useMemo(
    () =>
      session?.user?.id
        ? friendships.filter((f) => f.status === "pending" && f.addressee_id === session.user.id)
        : [],
    [friendships, session?.user?.id]
  );

  const unreadNotifCount = useMemo(
    () => notifications.filter((n) => !n.is_read).length,
    [notifications]
  );

  const unreadDmCount = useMemo(
    () => notifications.filter((n) => !n.is_read && n.kind === "dm").length,
    [notifications]
  );

  async function handleClickNotification(n: NotificationRow) {
    if (!n.is_read) {
      await supabase.from("notifications").update({ is_read: true }).eq("id", n.id);
      setNotifications((prev) => prev.map((x) => (x.id === n.id ? { ...x, is_read: true } : x)));
    }
    if (n.room_key && n.room_key.startsWith("dm:") && session?.user?.id) {
      const peerId = n.room_key.split(":").slice(1).find((uid) => uid !== session.user.id);
      if (peerId) handleOpenDm(peerId);
    } else if (n.room_key) {
      setChatRoom(n.room_key);
      setActiveTab("chat");
      setNotifOpen(false);
    } else if (n.kind === "friend_request") {
      setMessengerOpen(true);
      setNotifOpen(false);
    }
  }

  async function handleMarkAllNotifsRead() {
    if (!session?.user) return;
    await supabase
      .from("notifications")
      .update({ is_read: true })
      .eq("recipient_id", session.user.id)
      .eq("is_read", false);
    setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })));
  }

  async function handleClearNotifications() {
    if (!session?.user) return;
    await supabase.from("notifications").delete().eq("recipient_id", session.user.id);
    setNotifications([]);
  }

  async function handleAdminSendBroadcast(e: FormEvent) {
    e.preventDefault();
    if (!session || !isAdmin || !isAdminDevice || !broadcastBody.trim()) return;
    const { data, error } = await supabase.rpc("bfv_admin_broadcast", {
      p_title: broadcastTitle.trim(),
      p_body: broadcastBody.trim(),
      p_target_uid: broadcastTargetUid || null,
    });
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    const sent = (data as { sent_count?: number } | null)?.sent_count ?? 1;
    setBroadcastTitle("");
    setBroadcastBody("");
    setStatusNotice(`📢 Sent notification to ${sent} member(s)!`);
  }

  function handleCheckScammerId(e: FormEvent) {
    e.preventDefault();
    const q = lookupInput.trim().toLowerCase();
    if (!q) return;
    const blHit = blacklist.find(
      (b) => b.roblox_user_id.toLowerCase() === q || b.roblox_username.toLowerCase() === q
    );
    if (blHit) {
      setLookupResult(`🚫 BANNED SCAMMER — Roblox ${blHit.roblox_username || blHit.roblox_user_id}: ${blHit.reason}`);
      return;
    }
    const flaggedProf = Object.values(profiles).find(
      (p) =>
        (p.roblox_user_id || "").toLowerCase() === q ||
        p.roblox_username.toLowerCase() === q ||
        p.display_name.toLowerCase() === q
    );
    if (flaggedProf?.is_banned) {
      setLookupResult(`🚫 BANNED — ${flaggedProf.display_name}: ${flaggedProf.ban_reason}`);
    } else if (flaggedProf?.seller_tier === "flagged" || (flaggedProf?.report_count ?? 0) >= 2) {
      setLookupResult(`⚠️ WARNING — ${flaggedProf?.display_name} has ${flaggedProf?.report_count} open scam report(s) under Admin review.`);
    } else {
      setLookupResult(t(lang, "cleanIdMsg"));
    }
  }

  async function handleSubmitReport(e: FormEvent) {
    e.preventDefault();
    if (!session?.user || banState.banned || !reportAccusedId) return;
    const { error } = await supabase.from("scam_reports").insert({
      reporter_id: session.user.id,
      accused_id: reportAccusedId,
      room_key: chatRoom,
      reason: reportReason,
      details: reportDetails.trim(),
      evidence_urls: reportEvidenceUrl.trim() ? [reportEvidenceUrl.trim()] : [],
    });
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    setReportDetails("");
    setReportEvidenceUrl("");
    setStatusNotice(lang === "ar" ? "✓ تم استلام البلاغ مع الأدلة وسيتم مراجعته." : "✓ Report recorded for Admin evidence review.");
    loadPublicData(session);
  }

  async function handleAdminBan(rep: ScamReportRow) {
    if (!session || !canModerate) return;
    try {
      const fp = await getBrowserSoftSignal();
      const res = await callHubApi<{ ok: boolean; devices_banned: number }>(
        "admin_ban",
        { accused_id: rep.accused_id, reason: rep.reason, report_id: rep.id, web_fp: fp },
        session
      );
      setStatusNotice(
        `🔨 Multi-factor ban applied! Devices banned: ${res.devices_banned ?? 0} + Google Sub + Normalized Gmail + Roblox ID.`
      );
      loadPublicData(session);
      loadAdminMembers(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleAdminBanMemberDirect(memberId: string, name: string) {
    if (!session || !isAdmin || !isAdminDevice) return;
    const reason = window.prompt(`Ban ${name} (Gmail + All Devices + Roblox ID)? Reason:`, "Confirmed scam / fraud");
    if (!reason) return;
    try {
      const fp = await getBrowserSoftSignal();
      const res = await callHubApi<{ ok: boolean; devices_banned: number }>(
        "admin_ban",
        { accused_id: memberId, reason, web_fp: fp },
        session
      );
      setStatusNotice(`🔨 Banned ${name} (${res.devices_banned ?? 0} device(s) + Gmail + Roblox ID).`);
      loadPublicData(session);
      loadAdminMembers(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleAdminRenameMember(m: AdminMemberRow, resetToGoogle = false) {
    if (!session || !isAdmin || !isAdminDevice) return;
    let nextName = "";
    if (!resetToGoogle) {
      const entered = window.prompt(
        lang === "ar"
          ? `اكتب الاسم الجديد للعضو ${m.display_name} (أو اتركه فارغاً للعودة لاسم جوجل):`
          : `New display name for ${m.display_name} (leave empty to reset to Google name):`,
        m.display_name
      );
      if (entered === null) return;
      nextName = entered.trim();
    }
    const { data, error } = await supabase.rpc("bfv_admin_set_display_name", {
      p_target_uid: m.id,
      p_new_name: nextName,
    });
    if (error) {
      setStatusNotice(error.message);
      return;
    }
    const updatedName = (data as { display_name?: string } | null)?.display_name || nextName;
    setStatusNotice(`✓ Updated display name -> ${updatedName}`);
    loadAdminMembers(session);
    loadPublicData(session);
  }

  async function handleAdminSaveRates(e: FormEvent) {
    e.preventDefault();
    if (!session || !isAdmin || !isAdminDevice) return;
    try {
      const fp = await getBrowserSoftSignal();
      await callHubApi(
        "admin_set_rates",
        { anchor_price_egp: anchorEgp, usdt_to_egp: usdtEgp, web_fp: fp },
        session
      );
      setStatusNotice(`✓ Global site rate updated: Kitsune = ${anchorEgp} EGP | 1 USDT = ${usdtEgp} EGP`);
      loadPublicData(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  function handleSelectEditCatalog(slug: string) {
    setEditCatSlug(slug);
    const it = catalogMap.get(slug);
    if (it) {
      setEditCatPhys(String(it.physical_value ?? 0));
      setEditCatPerm(String(it.perm_value ?? 0));
      setEditCatDemand(String(it.demand ?? 0));
      setEditCatTrend(it.trend || "Stable");
      setEditCatIconUrl(it.icon_url || "");
    }
  }

  async function handleAdminSaveCatalog(e: FormEvent) {
    e.preventDefault();
    if (!session || !isAdmin || !isAdminDevice || !editCatSlug) return;
    try {
      const fp = await getBrowserSoftSignal();
      await callHubApi(
        "admin_update_catalog",
        {
          slug: editCatSlug,
          physical_value: Number(editCatPhys) || 0,
          perm_value: Number(editCatPerm) || 0,
          demand: Number(editCatDemand) || 0,
          trend: editCatTrend.trim() || "Stable",
          icon_url: editCatIconUrl.trim(),
          web_fp: fp,
        },
        session
      );
      setStatusNotice(`✓ ${t(lang, "adminCatalogSaved")} (${editCatSlug})`);
      loadPublicData(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleAdminToggleMod(m: AdminMemberRow) {
    if (!session || !isAdmin || !isAdminDevice) return;
    const nextRole = m.site_role === "mod" ? "member" : "mod";
    try {
      const fp = await getBrowserSoftSignal();
      await callHubApi("admin_set_role", { target_user_id: m.id, role: nextRole, web_fp: fp }, session);
      setStatusNotice(`✓ ${m.display_name} -> ${nextRole.toUpperCase()}`);
      loadAdminMembers(session);
      loadPublicData(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleRenameDevice(dev: DeviceEntry) {
    if (!session) return;
    const nextName = window.prompt("Device name (e.g. Home PC / Phone):", dev.device_label);
    if (!nextName || !nextName.trim()) return;
    try {
      await callHubApi("manage_device", { device_id: dev.id, op: "rename", label: nextName.trim() }, session);
      await runBanAndSessionCheck(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleRemoveDevice(dev: DeviceEntry) {
    if (!session) return;
    try {
      await callHubApi("manage_device", { device_id: dev.id, op: "remove" }, session);
      await runBanAndSessionCheck(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  async function handleAdminAdjustWallet(e: FormEvent) {
    e.preventDefault();
    if (!session || !isAdmin || !isAdminDevice || !walletTargetUid) return;
    try {
      const fp = await getBrowserSoftSignal();
      const res = await callHubApi<{ ok: boolean; wallet_egp: number; wallet_usdt: number }>(
        "admin_adjust_wallet",
        {
          target_user_id: walletTargetUid,
          delta_egp: Number(walletDeltaEgp) || 0,
          delta_usdt: Number(walletDeltaUsdt) || 0,
          note: walletNote.trim(),
          web_fp: fp,
        },
        session
      );
      setWalletDeltaEgp("0");
      setWalletDeltaUsdt("0");
      setWalletNote("");
      setStatusNotice(`✓ Wallet updated -> ${res.wallet_egp} EGP / $${res.wallet_usdt}`);
      loadPublicData(session);
      loadAdminMembers(session);
    } catch (err) {
      setStatusNotice(String(err));
    }
  }

  return (
    <div className="app-shell" dir={lang === "ar" ? "rtl" : "ltr"}>
      {/* Top Bar */}
      <header className="topbar">
        <div>
          <div className="brand-title">{t(lang, "brand")}</div>
          <div className="brand-sub">{t(lang, "subtitle")}</div>
        </div>

        <div className="controls-row">
          <span className="badge badge-hot">
            🟢 {t(lang, "onlineLabel")}: {onlineCount}
          </span>
          {latestRelease?.download_url && (
            <a className="btn btn-green" style={{ textDecoration: "none" }} href={latestRelease.download_url} target="_blank" rel="noreferrer">
              {t(lang, "downloadAppBtn")} v{latestRelease.version}
            </a>
          )}
          <select className="input" value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
            <option value="en">🌐 EN</option>
            <option value="ar">🌐 العربية</option>
          </select>

          {session ? (
            <>
              <div className="notif-wrap">
                <button
                  type="button"
                  className={`notif-bell-btn ${unreadDmCount > 0 ? "has-unread" : ""}`}
                  onClick={() => {
                    setMessengerOpen((v) => !v);
                    setNotifOpen(false);
                  }}
                  title={t(lang, "messengerTitle")}
                >
                  💬 {t(lang, "messengerBtn")}
                  {unreadDmCount > 0 && <span className="notif-badge">{unreadDmCount}</span>}
                </button>
                {messengerOpen && (
                  <div className="notif-dropdown">
                    <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                      <strong className="gold">{t(lang, "messengerTitle")}</strong>
                      <select
                        value={myProfile?.dm_policy || "friends"}
                        onChange={(e) => handleChangeDmPolicy(e.target.value as "everyone" | "friends" | "closed")}
                        style={{ maxWidth: 170 }}
                      >
                        <option value="everyone">{t(lang, "dmPolicyEveryone")}</option>
                        <option value="friends">{t(lang, "dmPolicyFriends")}</option>
                        <option value="closed">{t(lang, "dmPolicyClosed")}</option>
                      </select>
                    </div>
                    <input
                      className="input"
                      style={{ width: "100%", marginBottom: 8 }}
                      placeholder={`${t(lang, "membersDirTitle")}...`}
                      value={friendSearch}
                      onChange={(e) => setFriendSearch(e.target.value)}
                    />
                    {Object.values(profiles)
                      .filter((p) => {
                        if (p.id === session.user.id || p.is_banned) return false;
                        const q = friendSearch.trim().toLowerCase();
                        if (!q) return true;
                        return p.display_name.toLowerCase().includes(q) || (p.roblox_username || "").toLowerCase().includes(q);
                      })
                      .sort((a, b) => {
                        const fa = getFriendshipWith(a.id);
                        const fb = getFriendshipWith(b.id);
                        const score = (f?: FriendshipRow) =>
                          !f ? 4 : f.status === "pending" && f.addressee_id === session.user.id ? 0 : f.status === "accepted" ? 1 : f.status === "pending" ? 2 : 3;
                        return score(fa) - score(fb);
                      })
                      .slice(0, 20)
                      .map((p) => {
                        const fr = getFriendshipWith(p.id);
                        const isIncoming = fr?.status === "pending" && fr.addressee_id === session.user.id;
                        const isOutgoing = fr?.status === "pending" && fr.requester_id === session.user.id;
                        const isFriend = fr?.status === "accepted";
                        const isOnline = onlineUserIds.includes(p.id);
                        const canDm = canMessageUser(p);
                        const unreadFromPeer = notifications.filter(
                          (n) => n.kind === "dm" && !n.is_read && n.sender_id === p.id
                        ).length;
                        return (
                          <div key={`msg-${p.id}`} className="notif-item" style={{ cursor: "default" }}>
                            <div className="controls-row" style={{ justifyContent: "space-between" }}>
                              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                                <span className={`status-dot ${isOnline ? "on" : "off"}`} />
                                <RoleCrown role={p.site_role} lang={lang} />
                                <strong>{p.display_name}</strong>
                                {unreadFromPeer > 0 && <span className="notif-badge">{unreadFromPeer}</span>}
                              </span>
                              <span className="muted" style={{ fontSize: "0.75rem" }}>
                                {isOnline ? `🟢 ${t(lang, "onlineNow")}` : `⚫ ${t(lang, "offlineNow")}`}
                              </span>
                            </div>
                            <div className="controls-row" style={{ marginTop: 6, gap: 6 }}>
                              {isFriend ? (
                                <>
                                  <span className="badge badge-hot">{t(lang, "friendAcceptedBadge")}</span>
                                  <button type="button" className="btn btn-danger" style={{ padding: "3px 8px" }} onClick={() => handleFriendAction(p.id, "remove")}>
                                    {t(lang, "removeFriendBtn")}
                                  </button>
                                </>
                              ) : isIncoming ? (
                                <>
                                  <button type="button" className="btn btn-green" style={{ padding: "3px 8px" }} onClick={() => handleFriendAction(p.id, "accept")}>
                                    {t(lang, "acceptFriendBtn")}
                                  </button>
                                  <button type="button" className="btn btn-danger" style={{ padding: "3px 8px" }} onClick={() => handleFriendAction(p.id, "remove")}>
                                    {t(lang, "declineFriendBtn")}
                                  </button>
                                </>
                              ) : isOutgoing ? (
                                <>
                                  <span className="badge badge-gold">{t(lang, "friendPendingBadge")}</span>
                                  <button type="button" className="btn btn-danger" style={{ padding: "3px 8px" }} onClick={() => handleFriendAction(p.id, "remove")}>
                                    {t(lang, "cancelRequestBtn")}
                                  </button>
                                </>
                              ) : (
                                <button type="button" className="btn btn-primary" style={{ padding: "3px 8px" }} onClick={() => handleFriendAction(p.id, "add")}>
                                  {t(lang, "addFriendBtn")}
                                </button>
                              )}
                              {canDm && (
                                <button type="button" className="btn btn-green" style={{ padding: "3px 9px" }} onClick={() => handleOpenDm(p.id)}>
                                  {t(lang, "dmChatBtn")}
                                </button>
                              )}
                            </div>
                          </div>
                        );
                      })}
                  </div>
                )}
              </div>

              <div className="notif-wrap">
                <button
                  type="button"
                  className={`notif-bell-btn ${unreadNotifCount > 0 || pendingFriendRequests.length > 0 ? "has-unread" : ""}`}
                  onClick={() => {
                    setNotifOpen((v) => !v);
                    setMessengerOpen(false);
                  }}
                  title={t(lang, "notifBellTitle")}
                >
                  🔔 {lang === "ar" ? "الإشعارات" : "Alerts"}
                  {(unreadNotifCount > 0 || pendingFriendRequests.length > 0) && (
                    <span className="notif-badge">
                      {Math.max(unreadNotifCount, pendingFriendRequests.length)}
                    </span>
                  )}
                </button>
                {notifOpen && (
                  <div className="notif-dropdown">
                    <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                      <strong className="gold">{t(lang, "notifBellTitle")}</strong>
                      <div className="controls-row" style={{ gap: 4 }}>
                        <button type="button" className="btn" style={{ padding: "3px 8px", fontSize: "0.75rem" }} onClick={handleMarkAllNotifsRead}>
                          {t(lang, "markAllReadBtn")}
                        </button>
                        <button type="button" className="btn btn-danger" style={{ padding: "3px 8px", fontSize: "0.75rem" }} onClick={handleClearNotifications}>
                          🗑️
                        </button>
                      </div>
                    </div>

                    {pendingFriendRequests.length > 0 && (
                      <div style={{ marginBottom: 10 }}>
                        <div className="muted" style={{ marginBottom: 4 }}>
                          {t(lang, "pendingRequestsTitle")} ({pendingFriendRequests.length})
                        </div>
                        {pendingFriendRequests.map((fr) => {
                          const reqProf = profiles[fr.requester_id];
                          return (
                            <div key={`fr-${fr.id}`} className="notif-item unread">
                              <div style={{ marginBottom: 6 }}>
                                <RoleCrown role={reqProf?.site_role} lang={lang} />
                                <strong>{reqProf?.display_name || "Member"}</strong>
                              </div>
                              <div className="controls-row" style={{ gap: 6 }}>
                                <button type="button" className="btn btn-green" style={{ padding: "4px 9px" }} onClick={() => handleFriendAction(fr.requester_id, "accept")}>
                                  {t(lang, "acceptFriendBtn")}
                                </button>
                                <button type="button" className="btn btn-danger" style={{ padding: "4px 9px" }} onClick={() => handleFriendAction(fr.requester_id, "remove")}>
                                  {t(lang, "declineFriendBtn")}
                                </button>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {notifications.map((n) => (
                      <div
                        key={n.id}
                        className={`notif-item ${!n.is_read ? "unread" : ""}`}
                        onClick={() => handleClickNotification(n)}
                      >
                        <div className="controls-row" style={{ justifyContent: "space-between" }}>
                          <strong style={{ fontSize: "0.86rem" }}>
                            {n.kind === "broadcast" ? "📢 " : n.kind === "dm" ? "💬 " : "👥 "}
                            {n.title}
                          </strong>
                          <span className="muted" style={{ fontSize: "0.72rem" }}>
                            {new Date(n.created_at).toLocaleTimeString()}
                          </span>
                        </div>
                        <div className="muted" style={{ marginTop: 3 }}>{n.body}</div>
                      </div>
                    ))}
                    {notifications.length === 0 && pendingFriendRequests.length === 0 && (
                      <div className="muted">{t(lang, "notifEmpty")}</div>
                    )}
                  </div>
                )}
              </div>
              <span className="badge badge-gold">
                <RoleCrown role={myProfile?.site_role} lang={lang} />
                {myProfile?.display_name || "Member"}
                {myProfile?.desktop_verified ? " ✅" : ""}
              </span>
              {deviceCode && <span className="badge badge-neutral">{deviceCode}</span>}
              <span className="badge badge-hot">
                💰 {Number(myProfile?.wallet_egp ?? 0).toFixed(1)} EGP | ${Number(myProfile?.wallet_usdt ?? 0).toFixed(2)}
              </span>
              <button className="btn" onClick={handleLogout}>
                {t(lang, "signOut")}
              </button>
            </>
          ) : (
            <button className="btn btn-primary" onClick={handleGoogleLogin}>
              {t(lang, "signInGoogle")}
            </button>
          )}
        </div>
      </header>

      {banState.banned && (
        <div className="banner-ban">
          <strong>{t(lang, "bannedTitle")}</strong> — {t(lang, "bannedSub")}
          {banState.reason ? ` (${banState.reason})` : ""}
        </div>
      )}

      {statusNotice && <div className="banner-info">{statusNotice}</div>}

      {/* Main Navigation */}
      <nav className="tabbar">
        {(["catalog", "sellers", "bags", "chat", "safety"] as TabId[]).map((tb) => {
          const mapKey: Record<string, string> = {
            catalog: "tabCatalog",
            sellers: "tabSellers",
            bags: "tabBags",
            chat: "tabChat",
            safety: "tabSafety",
          };
          return (
            <button
              key={tb}
              className={`tab-btn ${activeTab === tb ? "active" : ""}`}
              onClick={() => setActiveTab(tb)}
            >
              {t(lang, mapKey[tb])}
              {tb === "chat" && (unreadNotifCount > 0 || pendingFriendRequests.length > 0) && (
                <span className="notif-badge" style={{ marginInlineStart: 6 }}>
                  {Math.max(unreadNotifCount, pendingFriendRequests.length)}
                </span>
              )}
            </button>
          );
        })}
        {isAdmin && isAdminDevice && (
          <button
            className={`tab-btn ${activeTab === "admin" ? "active" : ""}`}
            style={{ borderColor: "#ffd666" }}
            onClick={() => {
              setActiveTab("admin");
              loadAdminMembers(session);
            }}
          >
            {t(lang, "tabAdmin")}
          </button>
        )}
      </nav>

      {/* TAB 1: LIVE CATALOG + HORIZONTAL RISING/DROPPING SCROLLER + MEMBER OFFERS */}
      {activeTab === "catalog" && (
        <>
          <section className="card">
            <h4 style={{ margin: "0 0 8px 0" }} className="green">
              {t(lang, "risingStripTitle")}
            </h4>
            <div className="marquee-viewport">
              <div className={`marquee-track ${lang === "ar" ? "dir-ar" : ""}`}>
                {(() => {
                  const rising = catalog
                    .filter((c) => ["Overpaid", "Doing Well", "Recovering"].includes(c.trend) && c.physical_value > 0)
                    .slice(0, 16);
                  const loop = rising.length > 0 ? [...rising, ...rising] : [];
                  return loop.map((it, idx) => {
                    const cv = computeCashValuation(it.physical_value, kitsuneBfv, anchorEgp, usdtEgp);
                    return (
                      <div
                        key={`r-${it.slug}-${idx}`}
                        className="h-scroll-card rising"
                        onClick={() => setCatQuery(it.name)}
                      >
                        <div className="controls-row" style={{ gap: 6, flexWrap: "nowrap", marginBottom: 4 }}>
                          <FruitIcon slug={it.slug} name={it.name} iconUrl={it.icon_url} size={26} />
                          <strong style={{ fontSize: "0.9rem" }}>{it.name}</strong>
                        </div>
                        <div className="gold" style={{ fontWeight: 700, fontSize: "0.9rem" }}>
                          {formatValue(it.physical_value)} • {cv.fairEgp.toFixed(0)} EGP
                        </div>
                        <div className="controls-row" style={{ justifyContent: "space-between", marginTop: 4 }}>
                          <span className="muted">D{it.demand}/10</span>
                          <span className="badge badge-hot">{it.trend}</span>
                        </div>
                      </div>
                    );
                  });
                })()}
              </div>
            </div>

            <h4 style={{ margin: "12px 0 8px 0" }} className="amber">
              {t(lang, "otherStripTitle")}
            </h4>
            <div className="marquee-viewport">
              <div className={`marquee-track slow ${lang === "ar" ? "dir-ar" : ""}`}>
                {(() => {
                  const dropping = catalog
                    .filter((c) => !["Overpaid", "Doing Well", "Recovering"].includes(c.trend) && c.physical_value > 0)
                    .slice(0, 16);
                  const loop = dropping.length > 0 ? [...dropping, ...dropping] : [];
                  return loop.map((it, idx) => {
                    const cv = computeCashValuation(it.physical_value, kitsuneBfv, anchorEgp, usdtEgp);
                    return (
                      <div
                        key={`d-${it.slug}-${idx}`}
                        className="h-scroll-card dropping"
                        onClick={() => setCatQuery(it.name)}
                      >
                        <div className="controls-row" style={{ gap: 6, flexWrap: "nowrap", marginBottom: 4 }}>
                          <FruitIcon slug={it.slug} name={it.name} iconUrl={it.icon_url} size={26} />
                          <strong style={{ fontSize: "0.9rem" }}>{it.name}</strong>
                        </div>
                        <div className="gold" style={{ fontWeight: 700, fontSize: "0.9rem" }}>
                          {formatValue(it.physical_value)} • {cv.fairEgp.toFixed(0)} EGP
                        </div>
                        <div className="controls-row" style={{ justifyContent: "space-between", marginTop: 4 }}>
                          <span className="muted">D{it.demand}/10</span>
                          <span className={`badge ${trendColorClass(it.trend)}`}>{it.trend || "Stable"}</span>
                        </div>
                      </div>
                    );
                  });
                })()}
              </div>
            </div>
          </section>

          {listings.length > 0 && (
            <section className="card">
              <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                <h4 style={{ margin: 0 }} className="gold">
                  {t(lang, "memberOffersTitle")}
                </h4>
                <button className="btn" onClick={() => setActiveTab("sellers")}>
                  {t(lang, "tabSellers")} →
                </button>
              </div>
              <div className="h-scroll-strip">
                {listings.slice(0, 12).map((l) => {
                  const seller = profiles[l.seller_id];
                  return (
                    <div key={l.id} className="h-scroll-card" style={{ minWidth: 230 }}>
                      <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 4 }}>
                        <strong>
                        <RoleCrown role={seller?.site_role} lang={lang} />
                        {seller?.display_name || "Trader"}
                      </strong>
                        <span className="badge badge-neutral">{l.listing_type}</span>
                      </div>
                      <div className="green" style={{ fontSize: "0.85rem" }}>
                        {(l.offering_json ?? []).map((x) => x.name).join(" + ")} ({formatValue(l.offering_bfv)})
                      </div>
                      <div className="amber" style={{ fontSize: "0.85rem" }}>
                        {l.listing_type === "cash_sell"
                          ? `${l.cash_price_egp ?? "—"} EGP`
                          : `${(l.wanting_json ?? []).map((x) => x.name).join(" + ") || "Open"} (${formatValue(l.wanting_bfv)})`}
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>
          )}

          <section className="card">
          <div className="controls-row" style={{ marginBottom: 12 }}>
            <input
              className="input"
              style={{ flex: 1, minWidth: 230 }}
              placeholder={t(lang, "searchFruitPh")}
              value={catQuery}
              onChange={(e) => setCatQuery(e.target.value)}
            />
            <select value={catFilter} onChange={(e) => setCatFilter(e.target.value)}>
              <option value="ALL">{t(lang, "allCategories")}</option>
              <option value="Fruits">Fruits</option>
              <option value="Skins">Skins</option>
              <option value="Limiteds">Limiteds</option>
              <option value="Gamepasses">Gamepasses</option>
            </select>
            <select value={priceMode} onChange={(e) => setPriceMode(e.target.value as "physical" | "perm")}>
              <option value="physical">{t(lang, "modePhysical")}</option>
              <option value="perm">{t(lang, "modePerm")}</option>
            </select>
          </div>

          <div className="table-wrap" style={{ maxHeight: 580, overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>{t(lang, "colItem")}</th>
                  <th>{t(lang, "colCategory")}</th>
                  <th>{t(lang, "colBfv")}</th>
                  <th>{t(lang, "colCash")}</th>
                  <th>{t(lang, "colDemand")}</th>
                  <th>{t(lang, "colTrend")}</th>
                  <th>{t(lang, "colInStock")}</th>
                </tr>
              </thead>
              <tbody>
                {filteredCatalog.map((it) => {
                  const val = itemValueForMode(it, priceMode);
                  const cv = computeCashValuation(val, kitsuneBfv, anchorEgp, usdtEgp);
                  const holders = fruitHolderStats.get(it.slug);
                  return (
                    <tr key={it.slug}>
                      <td>
                        <div className="controls-row" style={{ gap: 8, flexWrap: "nowrap" }}>
                          <FruitIcon slug={it.slug} name={it.name} iconUrl={it.icon_url} size={28} />
                          <div>
                            <strong>{it.name}</strong>
                            {it.arabic_name && <div className="muted">{it.arabic_name}</div>}
                          </div>
                        </div>
                      </td>
                      <td>{it.category}</td>
                      <td className="gold">{formatValue(val)}</td>
                      <td>
                        {cv.fairEgp > 0 ? `${cv.fairEgp.toFixed(1)} EGP ($${cv.fairUsdt.toFixed(2)})` : "—"}
                      </td>
                      <td>{it.demand}/10</td>
                      <td>
                        <span className={`badge ${trendColorClass(it.trend)}`}>{it.trend || "Stable"}</span>
                      </td>
                      <td>
                        {holders ? (
                          <button
                            className="btn"
                            onClick={() => {
                              setSellerFruitFilter(it.name);
                              setActiveTab("sellers");
                            }}
                          >
                            {holders.totalUnits} ({holders.owners})
                          </button>
                        ) : (
                          <span className="muted">0</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
        </>
      )}

      {/* TAB 2: VERIFIED SELLERS & OFFERS */}
      {activeTab === "sellers" && (
        <>
          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "sellersTitle")}
            </h3>
            <div className="controls-row" style={{ marginBottom: 10 }}>
              <input
                className="input"
                style={{ flex: 1, minWidth: 220 }}
                placeholder={t(lang, "searchFruitPh")}
                value={sellerFruitFilter}
                onChange={(e) => setSellerFruitFilter(e.target.value)}
              />
              <label>
                <input type="checkbox" checked={onlyCanDoNow} onChange={(e) => setOnlyCanDoNow(e.target.checked)} />{" "}
                {t(lang, "filterCanDoNow")}
              </label>
              <label>
                <input type="checkbox" checked={onlyDesktopSynced} onChange={(e) => setOnlyDesktopSynced(e.target.checked)} />{" "}
                {t(lang, "filterDesktopOnly")}
              </label>
              <label>
                <input type="checkbox" checked={onlyRobloxVerified} onChange={(e) => setOnlyRobloxVerified(e.target.checked)} />{" "}
                {t(lang, "filterRobloxOnly")}
              </label>
              <label>
                <input type="checkbox" checked={onlyCashSellers} onChange={(e) => setOnlyCashSellers(e.target.checked)} />{" "}
                {t(lang, "filterCashOnly")}
              </label>
            </div>

            <div className="grid-cards">
              {filteredListings.map((l) => {
                const seller = profiles[l.seller_id];
                const match = myBag ? evaluateListingForMyBag(l, myBagCounts) : null;
                return (
                  <div key={l.id} className="card" style={{ marginBottom: 0, background: "var(--card-alt)" }}>
                    <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
                      <strong>
                        <RoleCrown role={seller?.site_role} lang={lang} />
                        {seller?.display_name || "Trader"}
                      </strong>
                      <div className="controls-row">
                        {seller?.desktop_verified && <span className="badge badge-hot">{t(lang, "desktopSyncedBadge")}</span>}
                        {seller?.roblox_verified && (
                          <span className="badge badge-gold">
                            {t(lang, "robloxVerifiedBadge")}: {seller.roblox_username}
                          </span>
                        )}
                        <span className="badge badge-neutral">Trust {seller?.trust_score ?? 100}%</span>
                      </div>
                    </div>

                    <div className="controls-row" style={{ gap: 6, marginBottom: 4 }}>
                      <span className="green">Offering:</span>
                      {(l.offering_json ?? []).map((x) => (
                        <span key={x.slug} className="badge badge-neutral" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                          <FruitIcon slug={x.slug} name={x.name} iconUrl={catalogMap.get(x.slug)?.icon_url} size={18} />
                          {x.qty > 1 ? `${x.qty}x ` : ""}{x.name}
                        </span>
                      ))}
                      <span className="gold">({formatValue(l.offering_bfv)})</span>
                    </div>
                    <div className="controls-row" style={{ gap: 6 }}>
                      <span className="amber">Wants:</span>
                      {l.listing_type === "cash_sell" ? (
                        <span>{l.cash_price_egp ?? "—"} EGP (${l.cash_price_usdt ?? "—"})</span>
                      ) : (
                        <>
                          {(l.wanting_json ?? []).map((x) => (
                            <span key={x.slug} className="badge badge-neutral" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                              <FruitIcon slug={x.slug} name={x.name} iconUrl={catalogMap.get(x.slug)?.icon_url} size={18} />
                              {x.qty > 1 ? `${x.qty}x ` : ""}{x.name}
                            </span>
                          ))}
                          <span>({formatValue(l.wanting_bfv)})</span>
                        </>
                      )}
                    </div>

                    <div className="controls-row" style={{ marginTop: 8 }}>
                      <span className={`badge ${l.beli_ok ? "badge-hot" : "badge-warn"}`}>
                        {l.beli_ok ? t(lang, "beliOk") : t(lang, "beliLock")}
                      </span>
                      {match && l.listing_type === "trade" && (
                        <span className={`badge ${match.status === "CAN_DO_NOW" ? "badge-hot" : match.status === "NEAR_MATCH" ? "badge-gold" : "badge-neutral"}`}>
                          {match.status === "CAN_DO_NOW"
                            ? t(lang, "canDoNow")
                            : match.status === "NEAR_MATCH"
                            ? `${t(lang, "nearMatch")}: ${match.missingNames.join(", ")}`
                            : `Missing: ${match.missingNames.slice(0, 2).join(", ")}`}
                        </span>
                      )}
                    </div>

                    {l.notes && <p className="muted" style={{ marginBottom: 6 }}>{l.notes}</p>}

                    <div className="controls-row" style={{ marginTop: 10 }}>
                      <button
                        className="btn btn-primary"
                        onClick={() => {
                          setChatRoom(`deal:${l.id}`);
                          setActiveTab("chat");
                        }}
                      >
                        {t(lang, "openChatBtn")}
                      </button>
                      {session?.user?.id === l.seller_id ? (
                        <>
                          <button className="btn btn-green" onClick={() => handleCompleteListing(l.id)}>
                            {t(lang, "markDoneBtn")}
                          </button>
                          <button className="btn btn-danger" onClick={() => handleDeleteListing(l.id)}>
                            {t(lang, "deleteOfferBtn")}
                          </button>
                        </>
                      ) : (
                        <button
                          className="btn btn-danger"
                          onClick={() => {
                            setReportAccusedId(l.seller_id);
                            setActiveTab("safety");
                          }}
                        >
                          {t(lang, "reportBtn")}
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
              {filteredListings.length === 0 && <div className="muted">No matching active seller offers yet.</div>}
            </div>
          </section>

          {session && !banState.banned ? (
            <section className="card">
              <h3 style={{ marginTop: 0 }} className="gold">
                {t(lang, "postOfferTitle")}
              </h3>
              {(() => {
                const bagItems = myBag?.items_json ?? [];
                const effectiveSource = newOfferSource === "bag" && bagItems.length > 0 ? "bag" : "catalog";
                const selectableList: Array<{ slug: string; label: string; unitBfv: number }> =
                  effectiveSource === "bag"
                    ? bagItems.map((b) => {
                        const c = catalogMap.get(b.slug);
                        const uv = c?.physical_value ?? b.unit_bfv ?? 0;
                        return { slug: b.slug, label: `${b.name} ×${b.qty} (${formatValue(uv)})`, unitBfv: uv };
                      })
                    : catalog.map((c) => ({
                        slug: c.slug,
                        label: `${c.name} (${formatValue(c.physical_value)})`,
                        unitBfv: c.physical_value,
                      }));
                const selectedValidSlug = selectableList.some((s) => s.slug === newOfferSlug)
                  ? newOfferSlug
                  : selectableList[0]?.slug || "kitsune";

                const previewItems =
                  newOfferBundle.length > 0
                    ? newOfferBundle
                    : [{ slug: selectedValidSlug, qty: Math.max(1, newOfferQty) }];
                const previewBfv = previewItems.reduce(
                  (sum, it) => sum + (catalogMap.get(it.slug)?.physical_value ?? 0) * it.qty,
                  0
                );
                const previewCash = computeCashValuation(previewBfv, kitsuneBfv, anchorEgp, usdtEgp);

                return (
                  <form onSubmit={handleCreateListing} style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                    <div className="controls-row">
                      <select value={newOfferType} onChange={(e) => setNewOfferType(e.target.value as "trade" | "cash_sell" | "cash_buy")}>
                        <option value="trade">In-Game Trade</option>
                        <option value="cash_sell">Cash Sell (EGP / USDT)</option>
                        <option value="cash_buy">Cash Buy (EGP / USDT)</option>
                      </select>
                      <select
                        value={effectiveSource}
                        onChange={(e) => {
                          const src = e.target.value as "bag" | "catalog";
                          setNewOfferSource(src);
                          if (src === "bag" && bagItems[0]) setNewOfferSlug(bagItems[0].slug);
                        }}
                      >
                        {bagItems.length > 0 && <option value="bag">{t(lang, "sourceMyBag")} ({bagItems.length})</option>}
                        <option value="catalog">{t(lang, "sourceAllCatalog")}</option>
                      </select>
                      <select
                        value={selectedValidSlug}
                        onChange={(e) => setNewOfferSlug(e.target.value)}
                      >
                        {selectableList.map((s) => (
                          <option key={s.slug} value={s.slug}>
                            {s.label}
                          </option>
                        ))}
                      </select>
                      <input
                        className="input"
                        type="number"
                        min={1}
                        max={99}
                        style={{ width: 68 }}
                        value={newOfferQty}
                        onChange={(e) => setNewOfferQty(Math.max(1, Number(e.target.value) || 1))}
                      />
                      <button
                        type="button"
                        className="btn"
                        onClick={() => {
                          setNewOfferBundle((prev) => {
                            const ex = prev.find((x) => x.slug === selectedValidSlug);
                            if (ex) {
                              return prev.map((x) =>
                                x.slug === selectedValidSlug ? { ...x, qty: x.qty + newOfferQty } : x
                              );
                            }
                            return [...prev, { slug: selectedValidSlug, qty: newOfferQty }];
                          });
                        }}
                      >
                        ➕ Bundle
                      </button>
                    </div>

                    {newOfferBundle.length > 0 && (
                      <div className="controls-row">
                        <span className="muted">Bundle:</span>
                        {newOfferBundle.map((b) => (
                          <button
                            key={b.slug}
                            type="button"
                            className="btn"
                            onClick={() => setNewOfferBundle((prev) => prev.filter((x) => x.slug !== b.slug))}
                          >
                            {catalogMap.get(b.slug)?.name || b.slug} ×{b.qty} ✕
                          </button>
                        ))}
                      </div>
                    )}

                    <div className="controls-row">
                      {newOfferType === "trade" ? (
                        <select value={newWantSlug} onChange={(e) => setNewWantSlug(e.target.value)}>
                          {catalog.map((c) => (
                            <option key={c.slug} value={c.slug}>
                              Want: {c.name} ({formatValue(c.physical_value)})
                            </option>
                          ))}
                        </select>
                      ) : (
                        <>
                          <select
                            value={newOfferPricing}
                            onChange={(e) => setNewOfferPricing(e.target.value as "site" | "custom")}
                          >
                            <option value="site">{t(lang, "priceModeSite")}</option>
                            <option value="custom">{t(lang, "priceModeCustom")}</option>
                          </select>
                          {newOfferPricing === "site" ? (
                            <span className="badge badge-hot">
                              🏷️ {previewCash.fairEgp.toFixed(1)} EGP (${previewCash.fairUsdt.toFixed(2)}) • {formatValue(previewBfv)}
                            </span>
                          ) : (
                            <>
                              <input
                                className="input"
                                type="number"
                                step="0.5"
                                placeholder="Price EGP"
                                value={newCashEgp}
                                onChange={(e) => setNewCashEgp(e.target.value)}
                              />
                              {newCashEgp && usdtEgp > 0 && (
                                <span className="muted">
                                  (${(Number(newCashEgp) / usdtEgp).toFixed(2)} USDT)
                                </span>
                              )}
                            </>
                          )}
                        </>
                      )}
                      <input
                        className="input"
                        style={{ flex: 1, minWidth: 180 }}
                        placeholder="Optional note..."
                        value={newOfferNotes}
                        onChange={(e) => setNewOfferNotes(e.target.value)}
                      />
                      <button className="btn btn-green" type="submit">
                        Post Offer
                      </button>
                    </div>
                  </form>
                );
              })()}
            </section>
          ) : (
            <div className="banner-info">{t(lang, "needLoginMsg")}</div>
          )}
        </>
      )}

      {/* TAB 3: LIVE BAGS & DESKTOP SYNC BRIDGE */}
      {activeTab === "bags" && (
        <>
          {session && !banState.banned ? (
            <div className="grid-cards" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(380px, 1fr))", marginBottom: 14 }}>
              <section className="card" style={{ marginBottom: 0 }}>
                <h3 style={{ marginTop: 0 }} className="gold">
                  {t(lang, "myBagTitle")}
                </h3>
                <p className="muted">{t(lang, "syncTokenHelp")}</p>
                <div className="controls-row" style={{ marginBottom: 10 }}>
                  <button className="btn btn-primary" onClick={handleGenerateSyncToken}>
                    {t(lang, "genSyncTokenBtn")}
                  </button>
                  {syncTokenOut && (
                    <input
                      className="input"
                      readOnly
                      value={syncTokenOut}
                      style={{ flex: 1 }}
                      onClick={(e) => (e.target as HTMLInputElement).select()}
                    />
                  )}
                </div>

                <form onSubmit={handleAddManualBagItem} className="controls-row">
                  <select value={manualBagSlug} onChange={(e) => setManualBagSlug(e.target.value)}>
                    {catalog.map((c) => (
                      <option key={c.slug} value={c.slug}>
                        {c.name} ({formatValue(c.physical_value)})
                      </option>
                    ))}
                  </select>
                  <input
                    className="input"
                    type="number"
                    min={1}
                    max={99}
                    style={{ width: 70 }}
                    value={manualBagQty}
                    onChange={(e) => setManualBagQty(Math.max(1, Number(e.target.value) || 1))}
                  />
                  <button className="btn btn-green" type="submit">
                    Save to My Bag
                  </button>
                </form>
                {myBag && (myBag.items_json ?? []).length > 0 && (
                  <div style={{ marginTop: 12 }}>
                    <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
                      <strong className="green">
                        {t(lang, "myBagItemsTitle")} {(myBag.items_json ?? []).length} types •{" "}
                        {formatValue(myBag.total_bfv)} (
                        {computeCashValuation(myBag.total_bfv, kitsuneBfv, anchorEgp, usdtEgp).fairEgp.toFixed(1)} EGP)
                      </strong>
                      {myProfile?.roblox_username && (
                        <span className="badge badge-gold">@{myProfile.roblox_username}</span>
                      )}
                    </div>
                    <div className="controls-row">
                      {(myBag.items_json ?? []).map((it) => {
                        const unitV = catalogMap.get(it.slug)?.physical_value ?? it.unit_bfv ?? 0;
                        const cv = computeCashValuation(unitV * it.qty, kitsuneBfv, anchorEgp, usdtEgp);
                        return (
                          <div
                            key={it.slug}
                            className="badge badge-neutral"
                            style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "5px 8px" }}
                          >
                            <FruitIcon slug={it.slug} name={it.name} iconUrl={catalogMap.get(it.slug)?.icon_url} size={20} />
                            <span>
                              <strong>{it.name}</strong> ×{it.qty} ({cv.fairEgp.toFixed(1)} EGP)
                            </span>
                            <button
                              type="button"
                              className="btn btn-green"
                              style={{ padding: "2px 6px", fontSize: "0.72rem" }}
                              onClick={() => {
                                setNewOfferSource("bag");
                                setNewOfferType("cash_sell");
                                setNewOfferSlug(it.slug);
                                setNewOfferQty(1);
                                setNewOfferBundle([]);
                                setActiveTab("sellers");
                              }}
                            >
                              {t(lang, "sellFromBagBtn")}
                            </button>
                            <button
                              type="button"
                              className="btn btn-danger"
                              style={{ padding: "2px 6px", fontSize: "0.72rem" }}
                              title="Remove from bag"
                              onClick={() => handleRemoveManualBagItem(it.slug)}
                            >
                              ✕
                            </button>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </section>

              <section className="card" style={{ marginBottom: 0 }}>
                <h3 style={{ marginTop: 0 }} className="gold">
                  {t(lang, "verifyRobloxTitle")}
                </h3>
                {myProfile?.roblox_verified ? (
                  <div className="green">
                    ✅ Verified: {myProfile.roblox_username} (ID: {myProfile.roblox_user_id})
                  </div>
                ) : (
                  <div className="controls-row">
                    <input
                      className="input"
                      placeholder="Roblox username..."
                      value={rbxUsernameInput}
                      onChange={(e) => setRbxUsernameInput(e.target.value)}
                    />
                    <button className="btn btn-primary" onClick={handleStartRobloxVerify}>
                      {t(lang, "startVerifyBtn")}
                    </button>
                    {rbxVerifyState && (
                      <div style={{ marginTop: 8, width: "100%" }}>
                        <div className="gold">Put this code in your Roblox Bio: {rbxVerifyState.code}</div>
                        <button className="btn btn-green" style={{ marginTop: 6 }} onClick={handleConfirmRobloxVerify}>
                          {t(lang, "confirmVerifyBtn")}
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </section>

              <section className="card" style={{ marginBottom: 0 }}>
                <h3 style={{ marginTop: 0 }} className="gold">
                  {t(lang, "devicesTitle")}
                </h3>
                <div className="muted" style={{ marginBottom: 8 }}>
                  Gmail: <strong className="gold">{emailNormalized || session.user.email}</strong> • Current Device:{" "}
                  <span className="badge badge-gold">{deviceCode || "DEV-..."}</span>
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  {myDevices.map((d) => (
                    <div key={d.id} className="controls-row" style={{ justifyContent: "space-between", background: "#0b1019", padding: "6px 8px", borderRadius: 6 }}>
                      <div>
                        <strong>{d.device_label}</strong> <span className="badge badge-neutral">{d.device_code}</span>{" "}
                        <span className="badge badge-hot">{d.signal_type === "desktop_hmac" ? "Desktop App" : d.platform_kind.toUpperCase()}</span>
                      </div>
                      <div className="controls-row">
                        <button className="btn" onClick={() => handleRenameDevice(d)}>✏️</button>
                        <button className="btn btn-danger" onClick={() => handleRemoveDevice(d)}>✕</button>
                      </div>
                    </div>
                  ))}
                  {myDevices.length === 0 && <div className="muted">Syncing device fingerprint...</div>}
                </div>
              </section>
            </div>
          ) : (
            <div className="banner-info">{t(lang, "needLoginMsg")}</div>
          )}

          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "bagsTitle")}
            </h3>
            <div className="grid-cards">
              {bags.map((b) => {
                const prof = profiles[b.user_id];
                const cv = computeCashValuation(b.total_bfv, kitsuneBfv, anchorEgp, usdtEgp);
                return (
                  <div key={b.user_id} className="card" style={{ marginBottom: 0, background: "var(--card-alt)" }}>
                    <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 6 }}>
                      <strong>
                        <RoleCrown role={prof?.site_role} lang={lang} />
                        {prof?.display_name || "Trader"}
                        {prof?.roblox_username && (
                          <span className="badge badge-gold" style={{ marginInlineStart: 6 }}>
                            @{prof.roblox_username}
                          </span>
                        )}
                      </strong>
                      <span className={`badge ${b.desktop_verified ? "badge-hot" : "badge-neutral"}`}>
                        {b.desktop_verified ? t(lang, "desktopSyncedBadge") : t(lang, "manualBadge")}
                      </span>
                    </div>
                    <div className="muted" style={{ marginBottom: 8 }}>
                      Total: <span className="gold">{formatValue(b.total_bfv)}</span> ({cv.fairEgp.toFixed(1)} EGP) • Top-4:{" "}
                      {formatValue(b.top4_bfv)}
                    </div>
                    <div className="controls-row">
                      {(b.items_json ?? []).map((it) => (
                        <span key={it.slug} className="badge badge-neutral" style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                          <FruitIcon slug={it.slug} name={it.name} iconUrl={catalogMap.get(it.slug)?.icon_url} size={18} />
                          {it.name} ×{it.qty}
                        </span>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          </section>
        </>
      )}

      {/* TAB 4: STANDALONE GLOBAL TRADE CHAT */}
      {activeTab === "chat" && (
        <section className="card">
          <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
            <h3 style={{ margin: 0 }} className="gold">
              {t(lang, "chatTitle")}
            </h3>
            <div className="controls-row">
              <button className={`btn ${chatRoom === "global" ? "btn-primary" : ""}`} onClick={() => setChatRoom("global")}>
                {t(lang, "roomGlobal")}
              </button>
              {chatRoom !== "global" && <span className="badge badge-gold">Room: {chatRoom}</span>}
              {canModerate && (
                <button className="btn btn-danger" onClick={() => handleClearChatRoom(chatRoom)}>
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
                      <RoleCrown role={sender?.site_role} lang={lang} />
                      <strong>{sender?.display_name || "Member"}</strong>{" "}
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
                          onClick={() => handleDeleteChatMessage(m.id)}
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
            <form onSubmit={handleSendChat} className="controls-row" style={{ marginTop: 10 }}>
              <input
                className="input"
                style={{ flex: 1 }}
                placeholder={t(lang, "chatPh")}
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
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
      )}

      {/* TAB 5: ANTI-SCAM CHECKER, REPORTS & ADMIN BAN COURT */}
      {activeTab === "safety" && (
        <>
          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "safetyTitle")}
            </h3>
            <form onSubmit={handleCheckScammerId} className="controls-row">
              <input
                className="input"
                style={{ flex: 1, minWidth: 240 }}
                placeholder={t(lang, "lookupPh")}
                value={lookupInput}
                onChange={(e) => setLookupInput(e.target.value)}
              />
              <button className="btn btn-primary" type="submit">
                {t(lang, "checkBtn")}
              </button>
            </form>
            {lookupResult && <div style={{ marginTop: 10, fontWeight: 700 }}>{lookupResult}</div>}

            {blacklist.length > 0 && (
              <div style={{ marginTop: 14 }}>
                <strong className="red">Confirmed Blacklisted Roblox IDs:</strong>
                <div className="controls-row" style={{ marginTop: 6 }}>
                  {blacklist.slice(0, 20).map((b) => (
                    <span key={b.roblox_user_id} className="badge badge-warn">
                      ID {b.roblox_user_id} ({b.roblox_username || "Unknown"}) — {b.reason}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </section>

          {session && !banState.banned && (
            <section className="card">
              <h3 style={{ marginTop: 0 }} className="gold">
                {t(lang, "reportTitle")}
              </h3>
              <p className="muted">{t(lang, "reportPolicy")}</p>
              <form onSubmit={handleSubmitReport} className="controls-row">
                <select value={reportAccusedId} onChange={(e) => setReportAccusedId(e.target.value)}>
                  <option value="">Select Accused Member...</option>
                  {Object.values(profiles)
                    .filter((p) => p.id !== session.user.id)
                    .map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.display_name} {p.roblox_username ? `(${p.roblox_username})` : ""}
                      </option>
                    ))}
                </select>
                <select value={reportReason} onChange={(e) => setReportReason(e.target.value)}>
                  <option value="Fake Value / Bait Switch">Fake Value / Bait Switch</option>
                  <option value="Cash Payment Scam">Cash Payment Scam</option>
                  <option value="Phishing Link">Phishing Link</option>
                  <option value="Fake Bag / Impersonation">Fake Bag / Impersonation</option>
                </select>
                <input
                  className="input"
                  placeholder="Screenshot / video proof URL..."
                  value={reportEvidenceUrl}
                  onChange={(e) => setReportEvidenceUrl(e.target.value)}
                />
                <input
                  className="input"
                  style={{ flex: 1, minWidth: 220 }}
                  placeholder="Exact trade/chat details..."
                  value={reportDetails}
                  onChange={(e) => setReportDetails(e.target.value)}
                />
                <button className="btn btn-danger" type="submit">
                  {t(lang, "submitReportBtn")}
                </button>
              </form>
            </section>
          )}

          {canModerate && (
            <section className="card">
              <h3 style={{ marginTop: 0 }} className="red">
                {t(lang, "adminCourtTitle")}
              </h3>
              {reports.map((rep) => {
                const accused = profiles[rep.accused_id];
                return (
                  <div key={rep.id} className="chat-msg" style={{ marginBottom: 8 }}>
                    <div className="controls-row" style={{ justifyContent: "space-between" }}>
                      <strong>
                        Report #{rep.id} vs {accused?.display_name || rep.accused_id} ({rep.reason})
                      </strong>
                      <span className="badge badge-warn">{rep.status}</span>
                    </div>
                    <p className="muted" style={{ margin: "4px 0" }}>
                      {rep.details}
                    </p>
                    {rep.status !== "ban_applied" && (
                      <button className="btn btn-danger" onClick={() => handleAdminBan(rep)}>
                        {t(lang, "banAllBtn")}
                      </button>
                    )}
                  </div>
                );
              })}

              <h3 style={{ marginTop: 18 }} className="gold">
                {t(lang, "adminWalletTitle")}
              </h3>
              {isAdmin && isAdminDevice && (
              <form onSubmit={handleAdminAdjustWallet} className="controls-row">
                <select value={walletTargetUid} onChange={(e) => setWalletTargetUid(e.target.value)}>
                  <option value="">Select Member...</option>
                  {Object.values(profiles).map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.display_name} ({Number(p.wallet_egp ?? 0).toFixed(1)} EGP / ${Number(p.wallet_usdt ?? 0).toFixed(2)})
                    </option>
                  ))}
                </select>
                <input
                  className="input"
                  type="number"
                  step="0.5"
                  style={{ width: 110 }}
                  placeholder="+/- EGP"
                  value={walletDeltaEgp}
                  onChange={(e) => setWalletDeltaEgp(e.target.value)}
                />
                <input
                  className="input"
                  type="number"
                  step="0.5"
                  style={{ width: 110 }}
                  placeholder="+/- USDT"
                  value={walletDeltaUsdt}
                  onChange={(e) => setWalletDeltaUsdt(e.target.value)}
                />
                <input
                  className="input"
                  style={{ flex: 1, minWidth: 160 }}
                  placeholder="Note (e.g. Deposit / Trade Credit)..."
                  value={walletNote}
                  onChange={(e) => setWalletNote(e.target.value)}
                />
                <button className="btn btn-green" type="submit">
                  {t(lang, "applyWalletBtn")}
                </button>
              </form>
              )}
            </section>
          )}
        </>
      )}
      {/* TAB 6: DEDICATED ADMIN CPANEL (Gmail + Admin Device Fingerprint Verified Only!) */}
      {activeTab === "admin" && isAdmin && isAdminDevice && (
        <>
          <section className="card">
            <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
              <h3 style={{ margin: 0 }} className="gold">
                {t(lang, "adminRatesTitle")}
              </h3>
              <span className="badge badge-hot">👑 Admin Device Verified: {deviceCode}</span>
            </div>
            <form onSubmit={handleAdminSaveRates} className="controls-row">
              <label className="muted">
                {t(lang, "kitsuneLabel")}{" "}
                <input
                  type="number"
                  className="input"
                  style={{ width: 95 }}
                  value={anchorEgp}
                  min={1}
                  onChange={(e) => setAnchorEgp(Math.max(1, Number(e.target.value) || 95))}
                />
              </label>
              <label className="muted">
                {t(lang, "usdtLabel")}{" "}
                <input
                  type="number"
                  className="input"
                  style={{ width: 95 }}
                  value={usdtEgp}
                  min={1}
                  onChange={(e) => setUsdtEgp(Math.max(1, Number(e.target.value) || 55))}
                />
              </label>
              <button className="btn btn-green" type="submit">
                💾 Save Global Rates
              </button>
            </form>
          </section>

          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "adminCatalogTitle")}
            </h3>
            <form onSubmit={handleAdminSaveCatalog} className="controls-row">
              <FruitIcon slug={editCatSlug} iconUrl={editCatIconUrl} size={28} />
              <select value={editCatSlug} onChange={(e) => handleSelectEditCatalog(e.target.value)}>
                {catalog.map((c) => (
                  <option key={c.slug} value={c.slug}>
                    {c.name} ({formatValue(c.physical_value)})
                  </option>
                ))}
              </select>
              <label className="muted">
                Phys:{" "}
                <input
                  type="number"
                  className="input"
                  style={{ width: 120 }}
                  value={editCatPhys}
                  onChange={(e) => setEditCatPhys(e.target.value)}
                />
              </label>
              <label className="muted">
                Perm:{" "}
                <input
                  type="number"
                  className="input"
                  style={{ width: 120 }}
                  value={editCatPerm}
                  onChange={(e) => setEditCatPerm(e.target.value)}
                />
              </label>
              <label className="muted">
                Demand:{" "}
                <input
                  type="number"
                  className="input"
                  style={{ width: 70 }}
                  min={0}
                  max={10}
                  value={editCatDemand}
                  onChange={(e) => setEditCatDemand(e.target.value)}
                />
              </label>
              <select value={editCatTrend} onChange={(e) => setEditCatTrend(e.target.value)}>
                {["Overpaid", "Doing Well", "Recovering", "Fluctuating", "Stable", "Underpaid", "Declining", "Lowering"].map((tr) => (
                  <option key={tr} value={tr}>
                    {tr}
                  </option>
                ))}
              </select>
              <input
                className="input"
                style={{ flex: 1, minWidth: 200 }}
                placeholder="Custom Icon URL (empty = default ./icons/slug.png)"
                value={editCatIconUrl}
                onChange={(e) => setEditCatIconUrl(e.target.value)}
              />
              <button className="btn btn-green" type="submit">
                {t(lang, "adminSaveCatalog")}
              </button>
            </form>
          </section>

          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "adminWalletTitle")}
            </h3>
            <form onSubmit={handleAdminAdjustWallet} className="controls-row">
              <select value={walletTargetUid} onChange={(e) => setWalletTargetUid(e.target.value)}>
                <option value="">Select Member...</option>
                {adminMembers.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name} ({m.email_normalized}) — {Number(m.wallet_egp ?? 0).toFixed(1)} EGP / ${Number(m.wallet_usdt ?? 0).toFixed(2)}
                  </option>
                ))}
              </select>
              <input
                className="input"
                type="number"
                step="0.5"
                style={{ width: 110 }}
                placeholder="+/- EGP"
                value={walletDeltaEgp}
                onChange={(e) => setWalletDeltaEgp(e.target.value)}
              />
              <input
                className="input"
                type="number"
                step="0.5"
                style={{ width: 110 }}
                placeholder="+/- USDT"
                value={walletDeltaUsdt}
                onChange={(e) => setWalletDeltaUsdt(e.target.value)}
              />
              <input
                className="input"
                style={{ flex: 1, minWidth: 160 }}
                placeholder="Note..."
                value={walletNote}
                onChange={(e) => setWalletNote(e.target.value)}
              />
              <button className="btn btn-green" type="submit">
                {t(lang, "applyWalletBtn")}
              </button>
            </form>
          </section>

          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "adminBroadcastTitle")}
            </h3>
            <form onSubmit={handleAdminSendBroadcast} className="controls-row">
              <select value={broadcastTargetUid} onChange={(e) => setBroadcastTargetUid(e.target.value)}>
                <option value="">{t(lang, "broadcastTargetAll")}</option>
                {adminMembers.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.display_name} ({m.email_normalized})
                  </option>
                ))}
              </select>
              <input
                className="input"
                style={{ minWidth: 200 }}
                placeholder={t(lang, "broadcastTitlePh")}
                value={broadcastTitle}
                onChange={(e) => setBroadcastTitle(e.target.value)}
              />
              <input
                className="input"
                style={{ flex: 1, minWidth: 240 }}
                placeholder={t(lang, "broadcastBodyPh")}
                value={broadcastBody}
                onChange={(e) => setBroadcastBody(e.target.value)}
              />
              <button className="btn btn-primary" type="submit">
                {t(lang, "sendBroadcastBtn")}
              </button>
            </form>
          </section>

          <section className="card">
            <h3 style={{ marginTop: 0 }} className="gold">
              {t(lang, "adminChatModTitle")}
            </h3>
            <form onSubmit={handleAdminSaveChatFilter} className="controls-row" style={{ marginBottom: 10 }}>
              <label>
                <input
                  type="checkbox"
                  checked={autoDeleteLinks}
                  onChange={(e) => setAutoDeleteLinks(e.target.checked)}
                />{" "}
                {t(lang, "autoLinksLabel")}
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={allowRobloxLinks}
                  onChange={(e) => setAllowRobloxLinks(e.target.checked)}
                />{" "}
                {t(lang, "allowRobloxLabel")}
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={autoDeleteProfanity}
                  onChange={(e) => setAutoDeleteProfanity(e.target.checked)}
                />{" "}
                {t(lang, "autoProfanityLabel")}
              </label>
              <div style={{ width: "100%" }}>
                <div className="muted" style={{ marginBottom: 4 }}>{t(lang, "blockedWordsLabel")}</div>
                <input
                  className="input"
                  style={{ width: "100%" }}
                  value={blockedWordsInput}
                  onChange={(e) => setBlockedWordsInput(e.target.value)}
                  placeholder="scam, cheat, hack, ..."
                />
              </div>
              <button className="btn btn-green" type="submit">
                {t(lang, "saveChatFilterBtn")}
              </button>
              <button type="button" className="btn btn-primary" onClick={() => handleClearChatRoom("global")}>
                {t(lang, "clearGlobalChatBtn")}
              </button>
              <button type="button" className="btn btn-danger" onClick={() => handleClearChatRoom("__ALL__")}>
                {t(lang, "clearAllChatsBtn")}
              </button>
            </form>
          </section>

          <section className="card">
            <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
              <h3 style={{ margin: 0 }} className="gold">
                {t(lang, "adminMembersTitle")}
              </h3>
              <button className="btn" onClick={() => loadAdminMembers(session)}>
                🔄 Refresh Members
              </button>
            </div>
            <div className="grid-cards">
              {adminMembers.map((m) => (
                <div key={m.id} className="card" style={{ marginBottom: 0, background: "var(--card-alt)" }}>
                  <div className="controls-row" style={{ justifyContent: "space-between" }}>
                    <strong>
                      <RoleCrown role={m.site_role} lang={lang} />
                      {m.display_name}
                    </strong>
                    <span className={`badge ${m.is_banned ? "badge-warn" : "badge-hot"}`}>
                      {m.is_banned ? "BANNED" : m.seller_tier}
                    </span>
                  </div>
                  <div className="muted" style={{ marginTop: 4 }}>
                    Gmail: <strong className="gold">{m.email_normalized || "—"}</strong>
                  </div>
                  <div className="muted">
                    Bag: <strong className="gold">{formatValue(m.bag_total_bfv)}</strong> ({m.bag_items_count} types) • Wallet:{" "}
                    <strong className="green">
                      {Number(m.wallet_egp ?? 0).toFixed(1)} EGP / ${Number(m.wallet_usdt ?? 0).toFixed(2)}
                    </strong>
                  </div>
                  {m.roblox_username && (
                    <div className="muted">
                      Roblox: {m.roblox_username} (ID: {m.roblox_user_id})
                    </div>
                  )}
                  <div style={{ marginTop: 8, display: "flex", flexDirection: "column", gap: 4 }}>
                    {(m.devices ?? []).map((d) => (
                      <div key={d.id} className="controls-row" style={{ justifyContent: "space-between", background: "#0b1019", padding: "4px 8px", borderRadius: 5, fontSize: "0.82rem" }}>
                        <span>
                          {d.device_label} <span className="badge badge-neutral">{d.device_code}</span>
                        </span>
                        <span className="muted">{d.signal_type}</span>
                      </div>
                    ))}
                  </div>
                  <div className="controls-row" style={{ marginTop: 10 }}>
                    <button className="btn btn-green" onClick={() => setWalletTargetUid(m.id)}>
                      💳 Select for Wallet
                    </button>
                    <button className="btn" onClick={() => handleAdminRenameMember(m, false)}>
                      {t(lang, "adminRenameBtn")}
                    </button>
                    <button className="btn" onClick={() => handleAdminRenameMember(m, true)}>
                      {t(lang, "adminResetNameBtn")}
                    </button>
                    {m.site_role !== "admin" && (
                      <button className="btn btn-primary" onClick={() => handleAdminToggleMod(m)}>
                        {m.site_role === "mod" ? t(lang, "adminRemoveMod") : t(lang, "adminMakeMod")}
                      </button>
                    )}
                    {!m.is_banned && (
                      <button className="btn btn-danger" onClick={() => handleAdminBanMemberDirect(m.id, m.display_name)}>
                        🔨 Ban All Devices + Gmail
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        </>
      )}

      {session && activeDmUid && (() => {
        const peer = profiles[activeDmUid];
        const isOnline = onlineUserIds.includes(activeDmUid);
        return (
          <div className="fb-chat-dock">
            <div className="fb-chat-header" onClick={() => setDmMinimized((v) => !v)}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <span className={`status-dot ${isOnline ? "on" : "off"}`} />
                <RoleCrown role={peer?.site_role} lang={lang} />
                <strong>{peer?.display_name || "Friend"}</strong>
                <span className="muted" style={{ fontSize: "0.75rem" }}>
                  ({isOnline ? t(lang, "onlineNow") : t(lang, "offlineNow")})
                </span>
              </span>
              <span className="controls-row" style={{ gap: 4 }}>
                <button
                  type="button"
                  className="btn"
                  style={{ padding: "2px 8px" }}
                  onClick={(e) => {
                    e.stopPropagation();
                    setDmMinimized((v) => !v);
                  }}
                >
                  {dmMinimized ? "▢" : "—"}
                </button>
                <button
                  type="button"
                  className="btn btn-danger"
                  style={{ padding: "2px 8px" }}
                  onClick={(e) => {
                    e.stopPropagation();
                    setActiveDmUid(null);
                  }}
                >
                  ✕
                </button>
              </span>
            </div>
            {!dmMinimized && (
              <>
                <div className="fb-chat-body" ref={dmBoxRef}>
                  {dmMessages.map((m) => {
                    const isMe = m.sender_id === session.user.id;
                    return (
                      <div key={`dm-${m.id}`} className={`fb-bubble-row ${isMe ? "me" : "them"}`}>
                        <div className="fb-bubble">{m.body}</div>
                        <div className="muted" style={{ fontSize: "0.7rem", marginTop: 2, display: "flex", gap: 6 }}>
                          <span>{new Date(m.created_at).toLocaleTimeString()}</span>
                          {isMe && (
                            <span className={m.read_at ? "green" : "muted"}>
                              {m.read_at ? t(lang, "msgSeen") : t(lang, "msgSent")}
                            </span>
                          )}
                          {isMe && (
                            <button
                              type="button"
                              style={{ background: "none", border: "none", color: "#ff6b6b", cursor: "pointer", padding: 0, fontSize: "0.72rem" }}
                              onClick={() => handleDeleteDmMessage(m.id)}
                            >
                              🗑️
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                  {dmMessages.length === 0 && (
                    <div className="muted" style={{ textAlign: "center", marginTop: 24 }}>
                      {lang === "ar" ? "ابدأ المحادثة الخاصة الآن..." : "Say hi to start chatting..."}
                    </div>
                  )}
                </div>
                <form onSubmit={handleSendDm} className="fb-chat-input">
                  <input
                    ref={dmInputRef}
                    className="input"
                    style={{ flex: 1 }}
                    placeholder={`${t(lang, "dmInputPh")}${peer?.display_name || ""}...`}
                    value={dmInput}
                    onChange={(e) => setDmInput(e.target.value)}
                  />
                  <button className="btn btn-primary" type="submit">
                    {t(lang, "sendBtn")}
                  </button>
                </form>
              </>
            )}
          </div>
        );
      })()}

      {toastNotif && (
        <div
          className="notif-toast"
          onClick={() => {
            const cur = toastNotif;
            setToastNotif(null);
            handleClickNotification(cur);
          }}
        >
          <div className="controls-row" style={{ justifyContent: "space-between", marginBottom: 4 }}>
            <strong className="gold">🔔 {toastNotif.title}</strong>
            <button
              type="button"
              className="btn"
              style={{ padding: "1px 6px", fontSize: "0.72rem" }}
              onClick={(e) => {
                e.stopPropagation();
                setToastNotif(null);
              }}
            >
              ✕
            </button>
          </div>
          <div className="muted">{toastNotif.body}</div>
        </div>
      )}
    </div>
  );
}
