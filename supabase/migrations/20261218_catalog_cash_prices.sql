-- Additive migration: dedicated EGP & USDT cash-price RPCs reusing the existing
-- custom_egp / custom_usdt / custom_perm_egp / custom_perm_usdt columns on catalog_items
-- and old_/new_*egp/*usdt columns on price_change_requests.
-- Never touches BFV trade values (physical_value / perm_value / demand / trend).
-- Security contract: follows docs/security-architecture.md

BEGIN;

-- 1. Distinguish cash-price requests from legacy BFV-value requests
ALTER TABLE public.price_change_requests
  ADD COLUMN IF NOT EXISTS request_kind TEXT NOT NULL DEFAULT 'bfv_value'
    CHECK (request_kind IN ('cash_price', 'bfv_value'));

-- 2. Admin direct update for EGP/USDT cash prices ONLY
CREATE OR REPLACE FUNCTION public.bfv_srv_admin_update_cash_prices(
  p_slug TEXT,
  p_custom_egp NUMERIC DEFAULT NULL,
  p_custom_usdt NUMERIC DEFAULT NULL,
  p_custom_perm_egp NUMERIC DEFAULT NULL,
  p_custom_perm_usdt NUMERIC DEFAULT NULL
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $$
DECLARE
  v_slug TEXT := LOWER(BTRIM(COALESCE(p_slug, '')));
  v_egp NUMERIC(12,2) := CASE WHEN p_custom_egp IS NULL OR p_custom_egp <= 0 THEN NULL ELSE ROUND(p_custom_egp, 2) END;
  v_usdt NUMERIC(12,2) := CASE WHEN p_custom_usdt IS NULL OR p_custom_usdt <= 0 THEN NULL ELSE ROUND(p_custom_usdt, 2) END;
  v_perm_egp NUMERIC(12,2) := CASE WHEN p_custom_perm_egp IS NULL OR p_custom_perm_egp <= 0 THEN NULL ELSE ROUND(p_custom_perm_egp, 2) END;
  v_perm_usdt NUMERIC(12,2) := CASE WHEN p_custom_perm_usdt IS NULL OR p_custom_perm_usdt <= 0 THEN NULL ELSE ROUND(p_custom_perm_usdt, 2) END;
BEGIN
  IF NOT private_security.is_trusted_server_call() THEN
    RAISE EXCEPTION 'Forbidden';
  END IF;
  IF v_slug = '' THEN
    RETURN jsonb_build_object('ok', false, 'error', 'slug required');
  END IF;

  UPDATE public.catalog_items
  SET
    custom_egp = v_egp,
    custom_usdt = v_usdt,
    custom_perm_egp = v_perm_egp,
    custom_perm_usdt = v_perm_usdt,
    updated_at = NOW()
  WHERE slug = v_slug;

  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', false, 'error', 'Catalog item not found');
  END IF;

  RETURN jsonb_build_object(
    'ok', true,
    'slug', v_slug,
    'custom_egp', v_egp,
    'custom_usdt', v_usdt,
    'custom_perm_egp', v_perm_egp,
    'custom_perm_usdt', v_perm_usdt
  );
END;
$$;

-- 3. Price-mod / mod submission for EGP/USDT cash price changes (requires Admin approval)
CREATE OR REPLACE FUNCTION public.bfv_srv_submit_cash_price_request(
  p_requester_id UUID,
  p_slug TEXT,
  p_new_egp NUMERIC DEFAULT NULL,
  p_new_usdt NUMERIC DEFAULT NULL,
  p_new_perm_egp NUMERIC DEFAULT NULL,
  p_new_perm_usdt NUMERIC DEFAULT NULL,
  p_reason TEXT DEFAULT ''
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $$
DECLARE
  v_slug TEXT := LOWER(BTRIM(COALESCE(p_slug, '')));
  v_reason TEXT := LEFT(BTRIM(COALESCE(p_reason, '')), 200);
  v_prof public.profiles%ROWTYPE;
  v_item public.catalog_items%ROWTYPE;
  v_egp NUMERIC(12,2) := CASE WHEN p_new_egp IS NULL OR p_new_egp <= 0 THEN NULL ELSE ROUND(p_new_egp, 2) END;
  v_usdt NUMERIC(12,2) := CASE WHEN p_new_usdt IS NULL OR p_new_usdt <= 0 THEN NULL ELSE ROUND(p_new_usdt, 2) END;
  v_perm_egp NUMERIC(12,2) := CASE WHEN p_new_perm_egp IS NULL OR p_new_perm_egp <= 0 THEN NULL ELSE ROUND(p_new_perm_egp, 2) END;
  v_perm_usdt NUMERIC(12,2) := CASE WHEN p_new_perm_usdt IS NULL OR p_new_perm_usdt <= 0 THEN NULL ELSE ROUND(p_new_perm_usdt, 2) END;
  v_req_id BIGINT;
BEGIN
  IF NOT private_security.is_trusted_server_call() THEN
    RAISE EXCEPTION 'Forbidden';
  END IF;

  SELECT * INTO v_prof FROM public.profiles WHERE id = p_requester_id;
  IF NOT FOUND OR v_prof.is_banned THEN
    RETURN jsonb_build_object('ok', false, 'error', 'Account not permitted');
  END IF;
  IF v_prof.site_role NOT IN ('price_mod', 'mod', 'admin') THEN
    RETURN jsonb_build_object('ok', false, 'error', 'Price Mod or Mod role required');
  END IF;

  SELECT * INTO v_item FROM public.catalog_items WHERE slug = v_slug;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', false, 'error', 'Catalog item not found');
  END IF;

  INSERT INTO public.price_change_requests (
    slug,
    item_name,
    requester_id,
    requester_name,
    request_kind,
    old_physical,
    old_perm,
    old_demand,
    old_trend,
    new_physical,
    new_perm,
    new_demand,
    new_trend,
    old_egp,
    old_usdt,
    old_perm_egp,
    old_perm_usdt,
    new_egp,
    new_usdt,
    new_perm_egp,
    new_perm_usdt,
    reason,
    status
  )
  VALUES (
    v_item.slug,
    v_item.name,
    p_requester_id,
    COALESCE(NULLIF(BTRIM(v_prof.display_name), ''), 'Mod'),
    'cash_price',
    v_item.physical_value,
    v_item.perm_value,
    v_item.demand,
    COALESCE(v_item.trend, 'Stable'),
    v_item.physical_value,
    v_item.perm_value,
    v_item.demand,
    COALESCE(v_item.trend, 'Stable'),
    v_item.custom_egp,
    v_item.custom_usdt,
    v_item.custom_perm_egp,
    v_item.custom_perm_usdt,
    v_egp,
    v_usdt,
    v_perm_egp,
    v_perm_usdt,
    v_reason,
    'pending'
  )
  RETURNING id INTO v_req_id;

  -- Notify all admins immediately
  INSERT INTO public.notifications (recipient_id, sender_id, kind, title, body, room_key)
  SELECT
    p.id,
    p_requester_id,
    'system',
    'Cash Price Change Request #' || v_req_id,
    COALESCE(NULLIF(BTRIM(v_prof.display_name), ''), 'Mod') || ' requested EGP/USDT update for ' || v_item.name
      || CASE WHEN v_egp IS NOT NULL THEN ' • ' || v_egp || ' EGP' ELSE ' • Auto EGP' END
      || CASE WHEN v_usdt IS NOT NULL THEN ' / $' || v_usdt || ' USDT' ELSE ' / Auto USDT' END,
    'admin:price_requests'
  FROM public.profiles p
  WHERE p.site_role = 'admin' AND NOT p.is_banned;

  RETURN jsonb_build_object('ok', true, 'request_id', v_req_id);
END;
$$;

-- 4. Admin approval/rejection for EGP/USDT cash price requests (never touches BFV trade values)
CREATE OR REPLACE FUNCTION public.bfv_srv_review_cash_price_request(
  p_admin_id UUID,
  p_request_id BIGINT,
  p_decision TEXT,
  p_review_note TEXT DEFAULT ''
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $$
DECLARE
  v_decision TEXT := LOWER(BTRIM(COALESCE(p_decision, '')));
  v_note TEXT := LEFT(BTRIM(COALESCE(p_review_note, '')), 200);
  v_req public.price_change_requests%ROWTYPE;
BEGIN
  IF NOT private_security.is_trusted_server_call() THEN
    RAISE EXCEPTION 'Forbidden';
  END IF;
  IF v_decision NOT IN ('approved', 'rejected') THEN
    RETURN jsonb_build_object('ok', false, 'error', 'Invalid decision');
  END IF;

  UPDATE public.price_change_requests
  SET
    status = v_decision,
    reviewed_by = p_admin_id,
    review_note = v_note,
    reviewed_at = NOW()
  WHERE id = p_request_id
    AND status = 'pending'
    AND request_kind = 'cash_price'
  RETURNING * INTO v_req;

  IF NOT FOUND THEN
    RETURN jsonb_build_object('ok', false, 'error', 'Pending cash price request not found');
  END IF;

  IF v_decision = 'approved' THEN
    UPDATE public.catalog_items
    SET
      custom_egp = v_req.new_egp,
      custom_usdt = v_req.new_usdt,
      custom_perm_egp = v_req.new_perm_egp,
      custom_perm_usdt = v_req.new_perm_usdt,
      updated_at = NOW()
    WHERE slug = v_req.slug;
  END IF;

  INSERT INTO public.notifications (recipient_id, sender_id, kind, title, body, room_key)
  VALUES (
    v_req.requester_id,
    p_admin_id,
    'system',
    CASE WHEN v_decision = 'approved'
      THEN 'Cash Price Approved: ' || v_req.item_name
      ELSE 'Cash Price Rejected: ' || v_req.item_name
    END,
    'Request #' || v_req.id || ' was ' || v_decision
      || CASE WHEN v_note <> '' THEN ': ' || v_note ELSE '' END,
    'admin:price_requests'
  );

  RETURN jsonb_build_object('ok', true, 'request_id', v_req.id, 'status', v_decision, 'slug', v_req.slug);
END;
$$;

REVOKE ALL ON FUNCTION public.bfv_srv_admin_update_cash_prices(TEXT, NUMERIC, NUMERIC, NUMERIC, NUMERIC) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.bfv_srv_admin_update_cash_prices(TEXT, NUMERIC, NUMERIC, NUMERIC, NUMERIC) TO service_role;

REVOKE ALL ON FUNCTION public.bfv_srv_submit_cash_price_request(UUID, TEXT, NUMERIC, NUMERIC, NUMERIC, NUMERIC, TEXT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.bfv_srv_submit_cash_price_request(UUID, TEXT, NUMERIC, NUMERIC, NUMERIC, NUMERIC, TEXT) TO service_role;

REVOKE ALL ON FUNCTION public.bfv_srv_review_cash_price_request(UUID, BIGINT, TEXT, TEXT) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.bfv_srv_review_cash_price_request(UUID, BIGINT, TEXT, TEXT) TO service_role;

COMMIT;
