import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Download,
  KeyRound,
  Languages,
  Link2,
  Puzzle,
  RefreshCw,
  Shield,
  Smartphone,
  Sparkles,
  Terminal,
  Trash2,
  Users,
  Wand2,
} from "lucide-react";
import { api, ApiError, type JevSettingsInfo } from "../api";
import type {
  ApiTokenInfo,
  DigestLLMProvider,
  DigestLLMSettingsInfo,
  DigestReasoningEffort,
  HouseholdUser,
  InviteRecord,
  TranslateTargetLang,
  UsageStats,
  UserPublic,
  XPairStartResponse,
} from "../types";
import { parseCookieInput } from "../utils/cookieParser";
import {
  baseUrlPlaceholderForProvider,
  formatReasoningEffortLabel,
  isKnownDefaultBaseUrl,
  isKnownDefaultModel,
  modelPlaceholderForProvider,
  REASONING_LEVEL_OPTIONS,
} from "../utils/digestLlm";
import { useHeadroom } from "../hooks/useHeadroom";
import { StandaloneStatusBarScrim } from "../components/StandaloneStatusBarScrim";
import { normalizeTargetLang, TRANSLATE_TARGET_LANGUAGES } from "../utils/translation";

interface SettingsPageProps {
  user: UserPublic;
  allowLocalBrowserCookies: boolean;
  onUserUpdated: (user: UserPublic) => void;
  onJevConfiguredChange?: (configured: boolean) => void;
  onTranslationConfiguredChange?: (configured: boolean) => void;
  canPromptInstall: boolean;
  isStandalone: boolean;
  isIos: boolean;
  onInstallApp: () => Promise<boolean>;
  initialTab?: SettingsTab;
  initialCredMode?: XCredMode;
  initialTokens?: ApiTokenInfo[];
  initialPairData?: XPairStartResponse | null;
  initialCurlInput?: string;
  overlayOpen?: boolean;
  headroomResetKey?: number;
  xCredentialsTick?: number;
}

type SettingsTab = "x" | "jev" | "account" | "admin";
export type XCredMode = "extension" | "curl" | "manual" | "browser";

export function resolveDefaultCredMode(
  allowLocalBrowserCookies: boolean,
  xUseLocalBrowser: boolean
): XCredMode {
  if (allowLocalBrowserCookies) return "browser";
  if (xUseLocalBrowser) return "manual";
  return "extension";
}

export function formatCountdownSeconds(totalSeconds: number): string {
  const clamped = Math.max(0, Math.floor(totalSeconds));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export const TokenScopeBadge: React.FC<{ scope?: string }> = ({ scope }) => {
  const isCookieSync = (scope || "full").toLowerCase() === "cookie_sync";
  return (
    <span
      title={
        isCookieSync
          ? "Least-privilege token restricted to PUT /api/twitter/credentials and GET /api/twitter/status"
          : "Full API access token"
      }
      className={`ml-2 px-1.5 py-0.5 rounded-full text-[10px] font-bold border ${
        isCookieSync
          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
          : "bg-[#1d9bf0]/15 text-[#1d9bf0] border-[#1d9bf0]/30"
      }`}
    >
      {isCookieSync ? "Cookie Sync Only" : "Full Access"}
    </span>
  );
};

export const SettingsPage: React.FC<SettingsPageProps> = ({
  user,
  allowLocalBrowserCookies,
  onUserUpdated,
  onJevConfiguredChange,
  onTranslationConfiguredChange,
  canPromptInstall,
  isStandalone,
  isIos,
  onInstallApp,
  initialTab = "x",
  initialCredMode,
  initialTokens = [],
  initialPairData = null,
  initialCurlInput = "",
  overlayOpen = false,
  headroomResetKey = 0,
  xCredentialsTick = 0,
}) => {
  const [tab, setTab] = useState<SettingsTab>(initialTab);
  const headerRef = useRef<HTMLElement | null>(null);
  const headroom = useHeadroom({
    headerRef,
    enabled: !overlayOpen,
    resetKey: `${tab}:${headroomResetKey}`,
  });
  useEffect(() => {
    setTab(initialTab);
  }, [initialTab]);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // X Account state
  const [credMode, setCredMode] = useState<XCredMode>(
    initialCredMode ?? resolveDefaultCredMode(allowLocalBrowserCookies, user.x_use_local_browser)
  );
  const [authToken, setAuthToken] = useState("");
  const [ct0, setCt0] = useState("");
  const [curlInput, setCurlInput] = useState(initialCurlInput);
  const [localBrowser, setLocalBrowser] = useState(user.x_local_browser || "brave");
  const [savingX, setSavingX] = useState(false);
  const [testingX, setTestingX] = useState(false);

  // Companion Browser Extension pairing state
  const [pairData, setPairData] = useState<XPairStartResponse | null>(initialPairData);
  const [startingPair, setStartingPair] = useState(false);
  const [pairRemainingSec, setPairRemainingSec] = useState(initialPairData?.expires_in_seconds ?? 0);
  const pairBaselineRef = useRef<{ connected: boolean; connectedAt: string | null } | null>(null);
  const prevXTickRef = useRef(xCredentialsTick);

  const parsedCurl = useMemo(() => parseCookieInput(curlInput), [curlInput]);

  // Jev & usage state
  const [jevInfo, setJevInfo] = useState<JevSettingsInfo | null>(null);
  const [usage, setUsage] = useState<UsageStats | null>(null);
  const [householdUsage, setHouseholdUsage] = useState<UsageStats | null>(null);
  const [personalKey, setPersonalKey] = useState("");
  const [personalModel, setPersonalModel] = useState(user.typesafe_model || "");
  const [autoRefreshMin, setAutoRefreshMin] = useState(user.auto_refresh_minutes || 0);
  const [allowBackgroundRefresh, setAllowBackgroundRefresh] = useState(true);
  const [savingPersonalJev, setSavingPersonalJev] = useState(false);

  // BYO Digest LLM state (personal override)
  const [digestLlmInfo, setDigestLlmInfo] = useState<DigestLLMSettingsInfo | null>(null);
  const [personalLlmProvider, setPersonalLlmProvider] = useState<DigestLLMProvider>(
    ((user.digest_llm_provider || "") as DigestLLMProvider) || ""
  );
  const [personalLlmKey, setPersonalLlmKey] = useState("");
  const [personalLlmModel, setPersonalLlmModel] = useState(user.digest_llm_model || "");
  const [personalLlmBaseUrl, setPersonalLlmBaseUrl] = useState(user.digest_llm_base_url || "");
  const [personalLlmReasoning, setPersonalLlmReasoning] = useState<DigestReasoningEffort>(
    (user.digest_llm_reasoning_effort as DigestReasoningEffort) || "default"
  );
  const [savingPersonalLlm, setSavingPersonalLlm] = useState(false);

  // API Tokens & password
  const [tokens, setTokens] = useState<ApiTokenInfo[]>(initialTokens);
  const [newTokenName, setNewTokenName] = useState("");
  const [revealedToken, setRevealedToken] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [currentPw, setCurrentPw] = useState("");
  const [newPw, setNewPw] = useState("");

  // Admin state
  const [householdUsers, setHouseholdUsers] = useState<HouseholdUser[]>([]);
  const [invites, setInvites] = useState<InviteRecord[]>([]);
  const [newUser, setNewUser] = useState({ username: "", display_name: "", password: "", role: "member" as "admin" | "member" });
  const [adminJevKey, setAdminJevKey] = useState("");
  const [adminJevModel, setAdminJevModel] = useState("jev-latest");
  const [adminCooldown, setAdminCooldown] = useState(30);
  const [adminJevConfigured, setAdminJevConfigured] = useState(false);
  const [adminHasDbKey, setAdminHasDbKey] = useState(false);
  const [adminHasEnvKey, setAdminHasEnvKey] = useState(false);
  const [savingAdminJev, setSavingAdminJev] = useState(false);

  // Admin shared Digest LLM state
  const [adminLlmProvider, setAdminLlmProvider] = useState<DigestLLMProvider>("openai");
  const [adminLlmKey, setAdminLlmKey] = useState("");
  const [adminLlmModel, setAdminLlmModel] = useState("");
  const [adminLlmBaseUrl, setAdminLlmBaseUrl] = useState("");
  const [adminLlmReasoning, setAdminLlmReasoning] = useState<DigestReasoningEffort>("default");
  const [adminLlmConfigured, setAdminLlmConfigured] = useState(false);
  const [adminLlmHasDbKey, setAdminLlmHasDbKey] = useState(false);
  const [adminLlmHasEnvKey, setAdminLlmHasEnvKey] = useState(false);
  const [savingAdminLlm, setSavingAdminLlm] = useState(false);

  const loadSettingsData = async () => {
    try {
      const [s, t] = await Promise.all([api.getSettings(), api.listTokens()]);
      setJevInfo(s.jev);
      setDigestLlmInfo(s.digest_llm || null);
      setUsage(s.usage);
      setHouseholdUsage(s.household_usage_summary);
      setPersonalModel(s.jev.personal_model || "");
      setPersonalLlmProvider(((s.digest_llm?.personal_provider || "") as DigestLLMProvider) || "");
      setPersonalLlmModel(s.digest_llm?.personal_model || "");
      setPersonalLlmBaseUrl(s.digest_llm?.personal_base_url || "");
      setPersonalLlmReasoning(
        (s.digest_llm?.personal_reasoning_effort ||
          s.user.digest_llm_reasoning_effort ||
          "default") as DigestReasoningEffort
      );
      setAutoRefreshMin(s.user.auto_refresh_minutes || 0);
      setAllowBackgroundRefresh(s.allow_background_refresh ?? true);
      onUserUpdated(s.user);
      setTokens(t.tokens);
      onJevConfiguredChange?.(s.jev.configured);
      onTranslationConfiguredChange?.(Boolean(s.translation?.llm_configured ?? s.digest_llm?.configured));
    } catch {
      // ignore transient error
    }
  };

  const loadAdminData = async () => {
    if (user.role !== "admin") return;
    try {
      const [uRes, iRes, jRes, lRes] = await Promise.all([
        api.adminListUsers(),
        api.adminListInvites(),
        api.adminGetJev(),
        api.adminGetDigestLLM(),
      ]);
      setHouseholdUsers(uRes.users);
      setInvites(iRes.invites);
      setAdminJevModel(jRes.typesafe_model);
      setAdminCooldown(jRes.refresh_cooldown_seconds);
      setAdminJevConfigured(jRes.jev_configured);
      setAdminHasDbKey(jRes.has_db_api_key);
      setAdminHasEnvKey(jRes.has_env_api_key);
      setHouseholdUsage(jRes.household_usage);
      setAdminLlmProvider(((lRes.provider || "openai") as DigestLLMProvider) || "openai");
      setAdminLlmModel(lRes.model || "");
      setAdminLlmBaseUrl(lRes.base_url || "");
      setAdminLlmReasoning((lRes.reasoning_effort || "default") as DigestReasoningEffort);
      setAdminLlmConfigured(lRes.configured);
      setAdminLlmHasDbKey(lRes.has_db_api_key);
      setAdminLlmHasEnvKey(lRes.has_env_api_key);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadSettingsData();
    if (user.role === "admin") loadAdminData();
  }, [user.role]);

  // Auto-refresh Settings & clear active pairing code when SSE reports extension pairing
  useEffect(() => {
    if (xCredentialsTick !== prevXTickRef.current) {
      prevXTickRef.current = xCredentialsTick;
      if (pairData) {
        setPairData(null);
        setPairRemainingSec(0);
        pairBaselineRef.current = null;
        setNotice(
          user.x_screen_name
            ? `Connected via Browser Extension as @${user.x_screen_name}!`
            : "X session synced via Browser Extension!"
        );
      }
      void loadSettingsData();
    }
  }, [xCredentialsTick]);

  // Pairing code live 1s countdown & 2.5s connection polling while waiting for extension
  useEffect(() => {
    if (!pairData) {
      setPairRemainingSec(0);
      return;
    }
    const expiresMs = Date.parse(pairData.expires_at);
    const computeRemaining = () => {
      if (Number.isNaN(expiresMs)) return 0;
      return Math.max(0, Math.ceil((expiresMs - Date.now()) / 1000));
    };
    setPairRemainingSec(computeRemaining());

    const tickId = window.setInterval(() => {
      setPairRemainingSec(computeRemaining());
    }, 1000);

    const pollId = window.setInterval(async () => {
      if (computeRemaining() <= 0) return;
      try {
        const st = await api.getXStatus();
        const base = pairBaselineRef.current;
        const newlyConnected =
          st.x_connected &&
          (!base || !base.connected || (st.x_connected_at && st.x_connected_at !== base.connectedAt));
        if (newlyConnected) {
          setPairData(null);
          setPairRemainingSec(0);
          pairBaselineRef.current = null;
          await loadSettingsData();
          setNotice(
            st.screen_name
              ? `Connected via Browser Extension as @${st.screen_name}!`
              : "X session synced via Browser Extension!"
          );
        }
      } catch {
        // Ignore transient polling error
      }
    }, 2500);

    return () => {
      window.clearInterval(tickId);
      window.clearInterval(pollId);
    };
  }, [pairData]);

  const copyText = (value: string, key: string) => {
    navigator.clipboard?.writeText(value);
    setCopiedId(key);
    setTimeout(() => setCopiedId((prev) => (prev === key ? null : prev)), 2000);
  };

  const handleStartPairing = async () => {
    setStartingPair(true);
    setError(null);
    setNotice(null);
    try {
      pairBaselineRef.current = {
        connected: Boolean(user.x_connected),
        connectedAt: user.x_connected_at ?? null,
      };
      const res = await api.startXPairing();
      setPairData(res);
      setPairRemainingSec(res.expires_in_seconds || 300);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to generate pairing code");
    } finally {
      setStartingPair(false);
    }
  };

  const handleSaveX = async (e: React.FormEvent) => {
    e.preventDefault();
    if (credMode === "extension") return;
    setSavingX(true);
    setError(null);
    setNotice(null);
    try {
      if (credMode === "curl") {
        if (!parsedCurl.valid) {
          setError(parsedCurl.hint || "Paste a valid Copy as cURL command or Cookie header.");
          setSavingX(false);
          return;
        }
        const saved = await api.saveXCredentials({ raw_input: curlInput });
        onUserUpdated(saved.user);
        setCurlInput("");
        setTestingX(true);
        try {
          const tested = await api.testXConnection();
          onUserUpdated(tested.user);
          setNotice(`Connected to X as @${tested.status.screenName || tested.status.name} (read-only).`);
        } catch (testErr) {
          setNotice("Encrypted X credentials saved.");
          setError(
            testErr instanceof ApiError
              ? `Credentials saved, but connection test failed: ${testErr.message}`
              : "Credentials saved, but connection test failed."
          );
        } finally {
          setTestingX(false);
        }
        return;
      }

      const payload =
        credMode === "browser"
          ? { use_local_browser: true, local_browser: localBrowser }
          : { auth_token: authToken, ct0 };
      const res = await api.saveXCredentials(payload);
      onUserUpdated(res.user);
      setAuthToken("");
      setCt0("");
      setNotice("Encrypted X credentials saved. Click Test Connection to verify your @handle.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save X credentials");
    } finally {
      setSavingX(false);
    }
  };

  const handleTestX = async () => {
    setTestingX(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.testXConnection();
      onUserUpdated(res.user);
      setNotice(`Connected to X as @${res.status.screenName || res.status.name} (read-only).`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Connection test failed");
    } finally {
      setTestingX(false);
    }
  };

  const handleDisconnectX = async () => {
    const res = await api.deleteXCredentials();
    onUserUpdated(res.user);
    setNotice("X credentials removed.");
  };

  const handleToggleReadingPref = async (patch: {
    infinite_scroll?: boolean;
    filter_comments?: boolean;
    auto_translate?: boolean;
    translate_target_lang?: TranslateTargetLang;
  }) => {
    setError(null);
    setNotice(null);
    try {
      const res = await api.updateSettings(patch);
      onUserUpdated(res.user);
      if (res.digest_llm) {
        setDigestLlmInfo(res.digest_llm);
        onTranslationConfiguredChange?.(Boolean(res.translation?.llm_configured ?? res.digest_llm.configured));
      }
      setNotice(
        patch.auto_translate !== undefined || patch.translate_target_lang !== undefined
          ? "Auto-translation preferences updated."
          : "Reading preferences updated."
      );
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to update preference");
    }
  };

  const handleSavePersonalJev = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingPersonalJev(true);
    setError(null);
    setNotice(null);
    try {
      const cleanRefresh = Number.isFinite(autoRefreshMin)
        ? Math.max(0, Math.min(1440, Math.trunc(autoRefreshMin)))
        : 0;
      const payload: Record<string, unknown> = {
        typesafe_model: personalModel.trim(),
        auto_refresh_minutes: cleanRefresh,
      };
      if (personalKey.trim()) payload.typesafe_api_key = personalKey.trim();
      const res = await api.updateSettings(payload);
      onUserUpdated(res.user);
      setJevInfo(res.jev);
      setUsage(res.usage);
      setHouseholdUsage(res.household_usage_summary);
      setPersonalModel(res.jev.personal_model || "");
      setAutoRefreshMin(res.user.auto_refresh_minutes || 0);
      setPersonalKey("");
      onJevConfiguredChange?.(res.jev.configured);
      setNotice("Jev preferences saved.");
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to update Jev settings");
    } finally {
      setSavingPersonalJev(false);
    }
  };

  const handlePersonalProviderChange = (nextProvider: DigestLLMProvider) => {
    setPersonalLlmProvider(nextProvider);
    if (isKnownDefaultModel(personalLlmModel)) setPersonalLlmModel("");
    if (isKnownDefaultBaseUrl(personalLlmBaseUrl)) setPersonalLlmBaseUrl("");
  };

  const handleAdminProviderChange = (nextProvider: DigestLLMProvider) => {
    setAdminLlmProvider(nextProvider);
    if (isKnownDefaultModel(adminLlmModel)) setAdminLlmModel("");
    if (isKnownDefaultBaseUrl(adminLlmBaseUrl)) setAdminLlmBaseUrl("");
  };

  const handleSavePersonalLlm = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingPersonalLlm(true);
    setError(null);
    setNotice(null);
    try {
      const payload: Record<string, unknown> = {
        digest_llm_provider: personalLlmProvider,
        digest_llm_model: personalLlmModel.trim(),
        digest_llm_base_url: personalLlmBaseUrl.trim(),
        digest_llm_reasoning_effort: personalLlmReasoning,
      };
      if (personalLlmKey.trim()) payload.digest_llm_api_key = personalLlmKey.trim();
      const res = await api.updateSettings(payload);
      onUserUpdated(res.user);
      setDigestLlmInfo(res.digest_llm || null);
      onTranslationConfiguredChange?.(Boolean(res.translation?.llm_configured ?? res.digest_llm?.configured));
      setPersonalLlmProvider(((res.digest_llm?.personal_provider || "") as DigestLLMProvider) || "");
      setPersonalLlmModel(res.digest_llm?.personal_model || "");
      setPersonalLlmBaseUrl(res.digest_llm?.personal_base_url || "");
      setPersonalLlmReasoning(
        (res.digest_llm?.personal_reasoning_effort ||
          res.user.digest_llm_reasoning_effort ||
          "default") as DigestReasoningEffort
      );
      setPersonalLlmKey("");
      setNotice("Personal AI Digest LLM settings saved.");
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to save AI Digest LLM settings");
    } finally {
      setSavingPersonalLlm(false);
    }
  };

  const handleClearPersonalLlmKey = async () => {
    setSavingPersonalLlm(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.updateSettings({ clear_digest_llm_api_key: true });
      onUserUpdated(res.user);
      setDigestLlmInfo(res.digest_llm || null);
      onTranslationConfiguredChange?.(Boolean(res.translation?.llm_configured ?? res.digest_llm?.configured));
      setPersonalLlmKey("");
      setNotice("Personal AI Digest LLM key removed.");
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to remove personal AI Digest LLM key");
    } finally {
      setSavingPersonalLlm(false);
    }
  };

  const handleSaveAdminLlm = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingAdminLlm(true);
    setError(null);
    setNotice(null);
    try {
      const lRes = await api.adminUpdateDigestLLM({
        provider: adminLlmProvider,
        api_key: adminLlmKey.trim() || undefined,
        model: adminLlmModel.trim(),
        base_url: adminLlmBaseUrl.trim(),
        reasoning_effort: adminLlmReasoning,
      });
      setAdminLlmKey("");
      setAdminLlmProvider(((lRes.provider || "openai") as DigestLLMProvider) || "openai");
      setAdminLlmModel(lRes.model || "");
      setAdminLlmBaseUrl(lRes.base_url || "");
      setAdminLlmReasoning((lRes.reasoning_effort || "default") as DigestReasoningEffort);
      setAdminLlmConfigured(lRes.configured);
      setAdminLlmHasDbKey(lRes.has_db_api_key);
      setAdminLlmHasEnvKey(lRes.has_env_api_key);
      await loadSettingsData();
      setNotice("Shared household AI Digest LLM configuration saved.");
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to save household AI Digest LLM config");
    } finally {
      setSavingAdminLlm(false);
    }
  };

  const handleClearAdminLlmKey = async () => {
    setSavingAdminLlm(true);
    setError(null);
    setNotice(null);
    try {
      const lRes = await api.adminUpdateDigestLLM({ clear_api_key: true });
      setAdminLlmKey("");
      setAdminLlmConfigured(lRes.configured);
      setAdminLlmHasDbKey(lRes.has_db_api_key);
      setAdminLlmHasEnvKey(lRes.has_env_api_key);
      await loadSettingsData();
      setNotice("Shared household AI Digest LLM key removed.");
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to remove shared AI Digest LLM key");
    } finally {
      setSavingAdminLlm(false);
    }
  };

  const handleClearPersonalJevKey = async () => {
    setSavingPersonalJev(true);
    setError(null);
    setNotice(null);
    try {
      const res = await api.updateSettings({ clear_typesafe_api_key: true });
      onUserUpdated(res.user);
      setJevInfo(res.jev);
      setUsage(res.usage);
      setHouseholdUsage(res.household_usage_summary);
      setPersonalKey("");
      onJevConfiguredChange?.(res.jev.configured);
      setNotice("Personal TypeSafe API key removed.");
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to remove personal Jev key");
    } finally {
      setSavingPersonalJev(false);
    }
  };

  const handleCreateToken = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTokenName.trim()) return;
    setError(null);
    try {
      const res = await api.createToken(newTokenName.trim());
      setRevealedToken(res.token);
      setNewTokenName("");
      await loadSettingsData();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create token");
    }
  };

  const handleRevokeToken = async (id: string) => {
    await api.revokeToken(id);
    await loadSettingsData();
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      await api.changePassword({ current_password: currentPw || undefined, new_password: newPw });
      setCurrentPw("");
      setNewPw("");
      setNotice("Password updated.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Password change failed");
    }
  };

  const handleAdminCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      await api.adminCreateUser(newUser);
      setNewUser({ username: "", display_name: "", password: "", role: "member" });
      await loadAdminData();
      setNotice("Household account created.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create user");
    }
  };

  const handleCreateInvite = async () => {
    const res = await api.adminCreateInvite("member", 72);
    await loadAdminData();
    copyText(res.invite.invite_url, res.invite.id);
    setNotice(`Invite link created and copied: ${res.invite.invite_url}`);
  };

  const handleSaveAdminJev = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingAdminJev(true);
    setError(null);
    setNotice(null);
    try {
      const cleanCooldown = Number.isFinite(adminCooldown)
        ? Math.max(0, Math.min(3600, Math.trunc(adminCooldown)))
        : 30;
      const jRes = await api.adminUpdateJev({
        typesafe_api_key: adminJevKey.trim() || undefined,
        typesafe_model: adminJevModel.trim(),
        refresh_cooldown_seconds: cleanCooldown,
      });
      setAdminJevKey("");
      setAdminJevModel(jRes.typesafe_model);
      setAdminCooldown(jRes.refresh_cooldown_seconds);
      setAdminJevConfigured(jRes.jev_configured);
      setAdminHasDbKey(jRes.has_db_api_key);
      setAdminHasEnvKey(jRes.has_env_api_key);
      setHouseholdUsage(jRes.household_usage);
      await loadSettingsData();
      setNotice("Household TypeSafe Jev configuration saved.");
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to save household Jev config");
    } finally {
      setSavingAdminJev(false);
    }
  };

  const handleClearAdminJevKey = async () => {
    setSavingAdminJev(true);
    setError(null);
    setNotice(null);
    try {
      const jRes = await api.adminUpdateJev({ clear_typesafe_api_key: true });
      setAdminJevKey("");
      setAdminJevConfigured(jRes.jev_configured);
      setAdminHasDbKey(jRes.has_db_api_key);
      setAdminHasEnvKey(jRes.has_env_api_key);
      setHouseholdUsage(jRes.household_usage);
      await loadSettingsData();
      setNotice("Shared household TypeSafe API key removed.");
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : "Failed to remove shared Jev key");
    } finally {
      setSavingAdminJev(false);
    }
  };

  const origin = typeof window !== "undefined" ? window.location.origin : "https://clean-x.yourdomain.com";

  return (
    <div className="flex flex-col min-h-[100dvh] xc-pb-mobile-nav md:pb-8">
      <StandaloneStatusBarScrim visible={headroom.hidden} />
      <header
        ref={headerRef}
        className={`sticky top-0 z-20 xc-header xc-safe-top border-b xc-border xc-headroom md:translate-y-0${
          headroom.hidden ? " xc-headroom-hidden" : ""
        }`}
        data-headroom-hidden={headroom.hidden ? "true" : "false"}
      >
        <div className="px-4 py-3.5">
          <h1 className="text-lg font-extrabold xc-text">Settings</h1>
          <p className="text-xs xc-muted mt-0.5">
            Signed in as <strong>{user.display_name}</strong> (@{user.username}) · {user.role}
          </p>
        </div>

        <div className="flex border-t xc-border overflow-x-auto">
          {[
            { id: "x" as SettingsTab, label: "X Account", icon: <KeyRound className="w-3.5 h-3.5" /> },
            { id: "jev" as SettingsTab, label: "AI & Jev", icon: <Sparkles className="w-3.5 h-3.5" /> },
            { id: "account" as SettingsTab, label: "Tokens & App", icon: <Smartphone className="w-3.5 h-3.5" /> },
            ...(user.role === "admin"
              ? [{ id: "admin" as SettingsTab, label: "Household Admin", icon: <Users className="w-3.5 h-3.5" /> }]
              : []),
          ].map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => {
                headroom.reset();
                setTab(t.id);
                setError(null);
                setNotice(null);
              }}
              className="flex-1 min-w-max px-4 py-3 text-xs font-bold flex items-center justify-center gap-1.5 xc-hover relative cursor-pointer"
            >
              <span className={tab === t.id ? "text-[#1d9bf0]" : "xc-muted"}>{t.icon}</span>
              <span className={tab === t.id ? "xc-text" : "xc-muted"}>{t.label}</span>
              {tab === t.id && (
                <span className="absolute bottom-0 inset-x-4 h-0.5 rounded-full bg-[#1d9bf0]" />
              )}
            </button>
          ))}
        </div>
      </header>

      <div className="p-4 flex flex-col gap-4">
        {notice && (
          <div className="px-3.5 py-2.5 rounded-xl bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 text-xs">
            {notice}
          </div>
        )}
        {error && (
          <div className="px-3.5 py-2.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-300 text-xs">
            {error}
          </div>
        )}

        {/* TAB 1: X ACCOUNT */}
        {tab === "x" && (
          <>
            <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-sm font-extrabold xc-text">Connected X Account (Read-Only)</h2>
                  <p className="text-xs xc-muted mt-0.5">
                    Cookies are encrypted at rest with Fernet and never returned to the browser. Write actions are completely disabled.
                  </p>
                </div>
                {user.x_connected ? (
                  <span className="px-2.5 py-1 rounded-full text-xs font-bold bg-emerald-500/15 text-emerald-400 border border-emerald-500/30 shrink-0 flex items-center gap-1">
                    <CheckCircle2 className="w-3.5 h-3.5" />
                    {user.x_screen_name ? `@${user.x_screen_name}` : "Saved"}
                  </span>
                ) : (
                  <span className="px-2.5 py-1 rounded-full text-xs font-bold xc-bg border xc-border xc-muted shrink-0">
                    Not connected
                  </span>
                )}
              </div>

              {user.x_connected && (
                <div className="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    type="button"
                    disabled={testingX}
                    onClick={handleTestX}
                    className="px-4 py-1.5 rounded-full bg-[#1d9bf0] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                  >
                    {testingX ? "Testing…" : "Test Connection"}
                  </button>
                  <button
                    type="button"
                    onClick={handleDisconnectX}
                    className="px-4 py-1.5 rounded-full border border-rose-500/40 text-rose-400 text-xs font-bold hover:bg-rose-500/10 cursor-pointer"
                  >
                    Disconnect
                  </button>
                </div>
              )}
            </section>

            <div className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-4">
              {/* 3 Clear X Account Connection Tabs (+ Local Browser in Dev Mode) */}
              <div className="flex flex-wrap gap-2" role="tablist" aria-label="X Account connection methods">
                <button
                  type="button"
                  role="tab"
                  aria-selected={credMode === "extension"}
                  onClick={() => {
                    setCredMode("extension");
                    setError(null);
                  }}
                  className={`px-3 py-1.5 rounded-full text-xs font-bold border flex items-center gap-1.5 cursor-pointer ${
                    credMode === "extension" ? "bg-[#1d9bf0] border-[#1d9bf0] text-white" : "xc-bg xc-border xc-muted"
                  }`}
                >
                  <Puzzle className="w-3.5 h-3.5" />
                  <span>Browser Extension</span>
                  <span
                    className={`text-[10px] px-1.5 py-0.2 rounded-full ${
                      credMode === "extension" ? "bg-white/20 text-white" : "bg-[#1d9bf0]/15 text-[#1d9bf0]"
                    }`}
                  >
                    1-Click
                  </span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={credMode === "curl"}
                  onClick={() => {
                    setCredMode("curl");
                    setError(null);
                  }}
                  className={`px-3 py-1.5 rounded-full text-xs font-bold border flex items-center gap-1.5 cursor-pointer ${
                    credMode === "curl" ? "bg-[#1d9bf0] border-[#1d9bf0] text-white" : "xc-bg xc-border xc-muted"
                  }`}
                >
                  <Terminal className="w-3.5 h-3.5" />
                  <span>Paste as cURL</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={credMode === "manual"}
                  onClick={() => {
                    setCredMode("manual");
                    setError(null);
                  }}
                  className={`px-3 py-1.5 rounded-full text-xs font-bold border flex items-center gap-1.5 cursor-pointer ${
                    credMode === "manual" ? "bg-[#1d9bf0] border-[#1d9bf0] text-white" : "xc-bg xc-border xc-muted"
                  }`}
                >
                  <KeyRound className="w-3.5 h-3.5" />
                  <span>Manual Tokens</span>
                </button>
                {allowLocalBrowserCookies && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={credMode === "browser"}
                    onClick={() => {
                      setCredMode("browser");
                      setError(null);
                    }}
                    className={`px-3 py-1.5 rounded-full text-xs font-bold border cursor-pointer ${
                      credMode === "browser" ? "bg-[#1d9bf0] border-[#1d9bf0] text-white" : "xc-bg xc-border xc-muted"
                    }`}
                  >
                    Local Browser (Dev)
                  </button>
                )}
              </div>

              {/* TAB A: COMPANION BROWSER EXTENSION (1-CLICK PAIRING + AUTO-SYNC) */}
              {credMode === "extension" && (
                <div className="flex flex-col gap-3.5">
                  <div className="p-3.5 rounded-xl xc-bg border xc-border flex flex-col gap-2.5">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="text-xs font-extrabold xc-text">Step 1 — Install Clean-X Session Sync (Brave / Chrome / Edge)</div>
                        <p className="text-[11px] xc-muted mt-0.5 leading-relaxed">
                          Unzip → open <code className="xc-text">brave://extensions</code> or{" "}
                          <code className="xc-text">chrome://extensions</code> → enable <strong>Developer mode</strong> → click{" "}
                          <strong>Load unpacked</strong>.
                        </p>
                      </div>
                      <a
                        href="/api/twitter/extension.zip"
                        download="clean-x-extension.zip"
                        className="px-3.5 py-2 rounded-full border border-[#1d9bf0]/40 bg-[#1d9bf0]/10 hover:bg-[#1d9bf0]/20 text-[#1d9bf0] text-xs font-bold flex items-center gap-1.5 shrink-0"
                      >
                        <Download className="w-3.5 h-3.5" />
                        Download Extension (.zip)
                      </a>
                    </div>
                  </div>

                  <div className="p-3.5 rounded-xl xc-bg border xc-border flex flex-col gap-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="text-xs font-extrabold xc-text">Step 2 — Pair Your Browser (Single-Use 5m Code)</div>
                        <p className="text-[11px] xc-muted mt-0.5">
                          Auto-syncs securely if X rotates your cookies using a least-privilege{" "}
                          <code className="xc-text">Cookie Sync Only</code> token you can revoke anytime.
                        </p>
                      </div>
                      <button
                        type="button"
                        disabled={startingPair}
                        onClick={handleStartPairing}
                        className="px-4 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold flex items-center gap-1.5 disabled:opacity-50 shrink-0 cursor-pointer"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 ${startingPair ? "animate-spin" : ""}`} />
                        {startingPair ? "Generating…" : pairData ? "Regenerate Code" : "Generate Pairing Code"}
                      </button>
                    </div>

                    {pairData && (
                      <div className="p-3.5 rounded-xl border border-[#1d9bf0]/30 bg-[#1d9bf0]/5 flex flex-col gap-3">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div>
                            <div className="text-[10px] uppercase tracking-wider font-bold xc-muted">Pairing Code</div>
                            <div
                              data-testid="pairing-code-display"
                              className="text-xl sm:text-2xl font-mono font-extrabold tracking-widest xc-text mt-0.5 select-all"
                            >
                              {pairData.code}
                            </div>
                          </div>
                          <div className="flex items-center gap-2">
                            <span
                              className={`px-2.5 py-1 rounded-full text-xs font-bold flex items-center gap-1 border ${
                                pairRemainingSec <= 0
                                  ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
                                  : pairRemainingSec <= 60
                                    ? "bg-amber-500/15 text-amber-300 border-amber-500/30"
                                    : "xc-bg xc-border xc-text"
                              }`}
                            >
                              <Clock className="w-3.5 h-3.5" />
                              {pairRemainingSec > 0 ? formatCountdownSeconds(pairRemainingSec) : "Expired"}
                            </span>
                            <button
                              type="button"
                              onClick={() => copyText(pairData.code, "pair-code")}
                              className="px-2.5 py-1 rounded-lg xc-bg border xc-border text-xs xc-text flex items-center gap-1 cursor-pointer"
                            >
                              {copiedId === "pair-code" ? (
                                <Check className="w-3.5 h-3.5 text-emerald-400" />
                              ) : (
                                <Copy className="w-3.5 h-3.5" />
                              )}
                              Code
                            </button>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            disabled={pairRemainingSec <= 0}
                            onClick={() => copyText(pairData.pair_bundle, "pair-bundle")}
                            className="px-4 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold flex items-center gap-1.5 disabled:opacity-50 cursor-pointer"
                          >
                            {copiedId === "pair-bundle" ? (
                              <Check className="w-3.5 h-3.5" />
                            ) : (
                              <Copy className="w-3.5 h-3.5" />
                            )}
                            {copiedId === "pair-bundle" ? "Quick-Connect Bundle Copied!" : "Copy Quick-Connect Bundle"}
                          </button>
                          {pairRemainingSec > 0 && (
                            <span className="text-[11px] xc-muted">
                              Paste into the extension popup — fills Server URL &amp; Code automatically. Waiting for sync…
                            </span>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* TAB B: PASTE AS CURL / COOKIE HEADER (NO INSTALL) */}
              {credMode === "curl" && (
                <form onSubmit={handleSaveX} className="flex flex-col gap-3">
                  <div>
                    <label htmlFor="curl-cookie-input" className="block text-xs font-bold xc-text mb-1">
                      Paste DevTools “Copy as cURL” or Raw Cookie Header (No Install)
                    </label>
                    <p className="text-[11px] xc-muted mb-2 leading-relaxed">
                      On <strong>https://x.com</strong>, open DevTools (<kbd className="px-1 py-0.5 rounded border xc-border font-mono text-[10px]">⌥⌘I</kbd> / F12) →{" "}
                      <strong>Network</strong> → right-click any <code className="xc-text">x.com</code> request →{" "}
                      <strong>Copy → Copy as cURL</strong> (bash or Windows cmd), or paste a raw <code className="xc-text">Cookie:</code> header.
                    </p>
                    <textarea
                      id="curl-cookie-input"
                      required
                      rows={5}
                      value={curlInput}
                      onChange={(e) => setCurlInput(e.target.value)}
                      placeholder={"curl 'https://x.com/i/api/graphql/...' \\\n  -H 'cookie: auth_token=...; ct0=...;'\n\n— or —\n\nCookie: auth_token=...; ct0=..."}
                      className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text font-mono"
                    />
                  </div>

                  {curlInput.trim() && (
                    <div
                      data-testid="curl-parse-feedback"
                      className={`px-3 py-2 rounded-xl border text-xs flex items-start gap-2 ${
                        parsedCurl.valid
                          ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
                          : "bg-amber-500/10 border-amber-500/30 text-amber-200"
                      }`}
                    >
                      {parsedCurl.valid ? (
                        <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5 text-emerald-400" />
                      ) : (
                        <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-amber-400" />
                      )}
                      <div>
                        <div className="font-bold">{parsedCurl.summary}</div>
                        {parsedCurl.valid ? (
                          <div className="text-[11px] opacity-85 mt-0.5">
                            Parsed {parsedCurl.cookieCount} cookies locally — only sanitized cookies are sent and Fernet-encrypted on the server.
                          </div>
                        ) : (
                          parsedCurl.hint && <div className="text-[11px] opacity-90 mt-0.5">{parsedCurl.hint}</div>
                        )}
                      </div>
                    </div>
                  )}

                  <button
                    type="submit"
                    disabled={savingX || testingX || !parsedCurl.valid}
                    className="self-start px-5 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                  >
                    {savingX
                      ? "Encrypting & Saving…"
                      : testingX
                        ? "Testing X Connection…"
                        : "Save & Test Connection"}
                  </button>
                </form>
              )}

              {/* TAB C: MANUAL TOKENS (auth_token + ct0) */}
              {credMode === "manual" && (
                <form onSubmit={handleSaveX} className="flex flex-col gap-3.5">
                  <div className="grid grid-cols-1 gap-3">
                    <div>
                      <label htmlFor="manual-auth-token" className="block text-xs font-semibold xc-muted mb-1">
                        auth_token
                      </label>
                      <input
                        id="manual-auth-token"
                        type="password"
                        required
                        value={authToken}
                        onChange={(e) => setAuthToken(e.target.value)}
                        placeholder="Paste auth_token value from x.com cookies"
                        className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text font-mono"
                      />
                    </div>
                    <div>
                      <label htmlFor="manual-ct0" className="block text-xs font-semibold xc-muted mb-1">
                        ct0
                      </label>
                      <input
                        id="manual-ct0"
                        type="password"
                        required
                        value={ct0}
                        onChange={(e) => setCt0(e.target.value)}
                        placeholder="Paste ct0 value from x.com cookies"
                        className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text font-mono"
                      />
                    </div>
                  </div>

                  <button
                    type="submit"
                    disabled={savingX}
                    className="self-start px-5 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                  >
                    {savingX ? "Encrypting & Saving…" : "Save Encrypted Credentials"}
                  </button>

                  <div className="mt-1 pt-3 border-t xc-border text-xs xc-muted space-y-1.5">
                    <div className="font-bold xc-text">How to copy auth_token &amp; ct0 manually:</div>
                    <ol className="list-decimal list-inside space-y-1">
                      <li>
                        Open <strong>https://x.com</strong> while signed in and open DevTools (
                        <kbd className="px-1 py-0.5 rounded border xc-border font-mono text-[10px]">⌥⌘I</kbd> or F12).
                      </li>
                      <li>
                        Go to <strong>Application → Storage → Cookies → https://x.com</strong> and copy{" "}
                        <code className="xc-text">auth_token</code> and <code className="xc-text">ct0</code>.
                      </li>
                    </ol>
                    <div className="pt-2">
                      <span className="font-semibold xc-text">Or 1-command CLI sync (macOS / Linux):</span>
                      <pre className="mt-1 p-2.5 rounded-xl xc-bg border xc-border overflow-x-auto text-[11px] xc-text">
                        {`CLEAN_X_TOKEN="<YOUR_API_TOKEN>" uv run --with browser-cookie3 python scripts/sync_brave_cookies.py --url ${origin} --verify`}
                      </pre>
                    </div>
                  </div>
                </form>
              )}

              {/* OPTIONAL TAB D: LOCAL BROWSER (DEV MODE ONLY) */}
              {credMode === "browser" && allowLocalBrowserCookies && (
                <form onSubmit={handleSaveX} className="flex flex-col gap-3.5">
                  <div>
                    <label htmlFor="local-browser-select" className="block text-xs font-semibold xc-muted mb-1">
                      Local Browser (Dev Mode)
                    </label>
                    <select
                      id="local-browser-select"
                      value={localBrowser}
                      onChange={(e) => setLocalBrowser(e.target.value)}
                      className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text"
                    >
                      <option value="brave">Brave</option>
                      <option value="chrome">Chrome</option>
                      <option value="firefox">Firefox</option>
                      <option value="arc">Arc</option>
                      <option value="edge">Edge</option>
                    </select>
                    <p className="text-[11px] xc-muted mt-1">
                      Reads local browser cookies directly via <code className="xc-text">ALLOW_LOCAL_BROWSER_COOKIES=true</code> (local development only).
                    </p>
                  </div>
                  <button
                    type="submit"
                    disabled={savingX}
                    className="self-start px-5 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                  >
                    {savingX ? "Saving…" : "Use Local Browser Cookies"}
                  </button>
                </form>
              )}
            </div>
          </>
        )}

        {/* TAB 2: TYPESAFE JEV & USAGE */}
        {tab === "jev" && (
          <>
            <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <h2 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
                <Sparkles className="w-4 h-4 text-[#1d9bf0]" />
                TypeSafe Jev Status & Usage
              </h2>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                <div className="p-3 rounded-xl xc-bg border xc-border">
                  <div className="text-[11px] xc-muted">API Status</div>
                  <div className={`text-sm font-extrabold mt-0.5 ${jevInfo?.configured ? "text-emerald-400" : "text-amber-400"}`}>
                    {jevInfo?.configured ? "Active" : "No Key"}
                  </div>
                </div>
                <div className="p-3 rounded-xl xc-bg border xc-border">
                  <div className="text-[11px] xc-muted">Effective Model</div>
                  <div className="text-sm font-extrabold xc-text mt-0.5 truncate">
                    {jevInfo?.effective_model || "jev-latest"}
                  </div>
                </div>
                <div className="p-3 rounded-xl xc-bg border xc-border">
                  <div className="text-[11px] xc-muted">Cache Hit Rate</div>
                  <div className="text-sm font-extrabold text-[#1d9bf0] mt-0.5">
                    {usage ? `${Math.round(usage.cache_hit_rate * 100)}%` : "0%"}
                  </div>
                </div>
                <div className="p-3 rounded-xl xc-bg border xc-border">
                  <div className="text-[11px] xc-muted">Est. Cost (You)</div>
                  <div className="text-sm font-extrabold xc-text mt-0.5">
                    ${usage ? usage.estimated_cost_usd.toFixed(4) : "0.0000"}
                  </div>
                </div>
              </div>

              {usage && (
                <div className="text-xs xc-muted flex flex-wrap gap-4 pt-1">
                  <span>Your calls: <strong className="xc-text">{usage.api_calls}</strong></span>
                  <span>Input tokens: <strong className="xc-text">{usage.input_tokens.toLocaleString()}</strong></span>
                  <span>Cache hits: <strong className="text-emerald-400">{usage.cache_hits}</strong></span>
                  <span>Shared cache entries: <strong className="xc-text">{usage.cached_scores_total}</strong></span>
                  {usage.models.length > 0 && (
                    <span>
                      Resolved models:{" "}
                      <strong className="xc-text">
                        {usage.models.map((m) => `${m.model} (${m.calls})`).join(", ")}
                      </strong>
                    </span>
                  )}
                </div>
              )}
            </section>

            <form onSubmit={handleSavePersonalJev} className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <h3 className="text-sm font-bold xc-text">Personal Overrides & Auto-Refresh</h3>
              <p className="text-xs xc-muted">
                {jevInfo?.has_household_key
                  ? "Your household already has a shared TypeSafe API key configured. Only set a personal key if you want your own billing."
                  : "No household key is configured yet. Add your personal TypeSafe API key below, or configure a shared household key."}
                {user.role === "admin" && !jevInfo?.has_household_key && (
                  <>
                    {" "}
                    <button
                      type="button"
                      onClick={() => {
                        setTab("admin");
                        setError(null);
                        setNotice(null);
                      }}
                      className="text-[#1d9bf0] font-semibold hover:underline cursor-pointer"
                    >
                      Open Household Admin →
                    </button>
                  </>
                )}
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold xc-muted mb-1">
                    Personal TypeSafe API Key (optional)
                  </label>
                  <input
                    type="password"
                    value={personalKey}
                    onChange={(e) => setPersonalKey(e.target.value)}
                    placeholder={jevInfo?.has_personal_key ? "•••••••• (saved)" : "ts_..."}
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text font-mono"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold xc-muted mb-1">
                    Model Override (default: {jevInfo?.household_model || "jev-latest"})
                  </label>
                  <input
                    type="text"
                    value={personalModel}
                    onChange={(e) => setPersonalModel(e.target.value)}
                    placeholder="jev-latest or jev-1.16.0"
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text font-mono"
                  />
                </div>
              </div>
              <div>
                <label htmlFor="auto-refresh-select" className="block text-xs font-semibold xc-muted mb-1">
                  Background Auto-Refresh (Pre-Warmed Instant Opens)
                </label>
                <select
                  id="auto-refresh-select"
                  value={autoRefreshMin}
                  onChange={(e) => setAutoRefreshMin(Number(e.target.value))}
                  disabled={!allowBackgroundRefresh}
                  className="w-full sm:max-w-xs px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text disabled:opacity-50"
                >
                  <option value={0}>Off (Manual refresh only)</option>
                  <option value={15}>Every 15 min</option>
                  <option value={30}>Every 30 min</option>
                  <option value={60}>Every 60 min</option>
                  {![0, 15, 30, 60].includes(autoRefreshMin) && (
                    <option value={autoRefreshMin}>Every {autoRefreshMin} min (custom)</option>
                  )}
                </select>
                <p className="text-[11px] xc-muted mt-1 leading-snug">
                  {allowBackgroundRefresh
                    ? "Gently pre-fetches a small batch (25 posts) and pre-scores with Jev in the background while active, pausing automatically on X rate limits or inactivity (>7 days)."
                    : "Background auto-refresh is disabled on this server (ALLOW_BACKGROUND_REFRESH=false)."}
                </p>
                {allowBackgroundRefresh && user.bg_refresh_note && (
                  <div
                    className={`mt-2 px-3 py-2 rounded-xl border text-[11px] ${
                      user.bg_refresh_status === "ok"
                        ? "bg-emerald-500/10 border-emerald-500/30 text-emerald-300"
                        : user.bg_refresh_status === "auth_error" || user.bg_refresh_status === "error"
                          ? "bg-rose-500/10 border-rose-500/30 text-rose-300"
                          : "bg-amber-500/10 border-amber-500/30 text-amber-300"
                    }`}
                  >
                    {user.bg_refresh_note}
                  </div>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  disabled={savingPersonalJev}
                  className="px-5 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                >
                  {savingPersonalJev ? "Saving…" : "Save Preferences"}
                </button>
                {jevInfo?.has_personal_key && (
                  <button
                    type="button"
                    disabled={savingPersonalJev}
                    onClick={handleClearPersonalJevKey}
                    className="px-4 py-2 rounded-full border border-rose-500/40 text-rose-400 text-xs font-bold hover:bg-rose-500/10 disabled:opacity-50 cursor-pointer"
                  >
                    Remove Personal Key
                  </button>
                )}
              </div>
            </form>

            {/* Personal AI Digest Provider (BYO LLM) */}
            <form
              id="ai-digest-llm-settings"
              onSubmit={handleSavePersonalLlm}
              className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-bold xc-text flex items-center gap-1.5">
                  <Wand2 className="w-4 h-4 text-[#1d9bf0]" />
                  AI Digest LLM (Personal Override)
                </h3>
                <span className={`text-xs font-bold ${digestLlmInfo?.configured ? "text-emerald-400" : "text-amber-400"}`}>
                  {digestLlmInfo?.configured
                    ? `${digestLlmInfo.effective_provider} · ${digestLlmInfo.effective_model} · Reasoning: ${formatReasoningEffortLabel(digestLlmInfo.effective_reasoning_effort)}`
                    : "Not configured"}
                </span>
              </div>
              <p className="text-xs xc-muted">
                {digestLlmInfo?.has_household_key
                  ? "Your household has a shared AI Digest LLM configured. Set a personal provider/key here only if you want your own billing or model (you can always adjust your Reasoning Level safely even when using the household key)."
                  : "Bring your own OpenAI-compatible (OpenAI, OpenRouter, Groq, Together, Ollama), DeepSeek, Anthropic, or Google Gemini API key to generate customizable AI briefings on the Digest tab."}
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="personal-llm-provider" className="block text-xs font-semibold xc-muted mb-1">
                    Provider
                  </label>
                  <select
                    id="personal-llm-provider"
                    value={personalLlmProvider}
                    onChange={(e) => handlePersonalProviderChange(e.target.value as DigestLLMProvider)}
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text"
                  >
                    <option value="">Inherit household ({digestLlmInfo?.household_provider || "none"})</option>
                    <option value="openai">OpenAI / OpenAI-Compatible</option>
                    <option value="deepseek">DeepSeek</option>
                    <option value="anthropic">Anthropic (Claude)</option>
                    <option value="gemini">Google Gemini</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="personal-llm-key" className="block text-xs font-semibold xc-muted mb-1">
                    Personal API Key (Fernet-encrypted)
                  </label>
                  <input
                    id="personal-llm-key"
                    type="password"
                    value={personalLlmKey}
                    onChange={(e) => setPersonalLlmKey(e.target.value)}
                    placeholder={digestLlmInfo?.has_personal_key ? "•••••••• (saved)" : "sk-... / sk-ant-... / AIza..."}
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text font-mono"
                  />
                </div>
                <div>
                  <label htmlFor="personal-llm-model" className="block text-xs font-semibold xc-muted mb-1">
                    Model (optional)
                  </label>
                  <input
                    id="personal-llm-model"
                    type="text"
                    value={personalLlmModel}
                    onChange={(e) => setPersonalLlmModel(e.target.value)}
                    placeholder={modelPlaceholderForProvider(
                      personalLlmProvider || digestLlmInfo?.household_provider
                    )}
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text font-mono"
                  />
                  {(personalLlmProvider === "deepseek" ||
                    (!personalLlmProvider && digestLlmInfo?.household_provider === "deepseek")) && (
                    <p className="text-[11px] xc-muted mt-1 leading-snug">
                      Use <code className="xc-text">deepseek-flash</code> for fast, low-cost digests or{" "}
                      <code className="xc-text">deepseek-v4-pro</code> for flagship reasoning (legacy{" "}
                      <code className="xc-text">deepseek-chat</code>/<code className="xc-text">deepseek-reasoner</code>{" "}
                      were retired).
                    </p>
                  )}
                </div>
                <div>
                  <label htmlFor="personal-llm-base-url" className="block text-xs font-semibold xc-muted mb-1">
                    Custom Base URL (DeepSeek, OpenRouter, Groq, Ollama…)
                  </label>
                  <input
                    id="personal-llm-base-url"
                    type="text"
                    value={personalLlmBaseUrl}
                    onChange={(e) => setPersonalLlmBaseUrl(e.target.value)}
                    placeholder={baseUrlPlaceholderForProvider(
                      personalLlmProvider || digestLlmInfo?.household_provider
                    )}
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text font-mono"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label htmlFor="personal-llm-reasoning" className="block text-xs font-semibold xc-muted mb-1">
                    Reasoning Level
                  </label>
                  <select
                    id="personal-llm-reasoning"
                    value={personalLlmReasoning}
                    onChange={(e) => setPersonalLlmReasoning(e.target.value as DigestReasoningEffort)}
                    className="w-full sm:max-w-xs px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text"
                  >
                    {REASONING_LEVEL_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                  <p className="text-[11px] xc-muted mt-1">
                    {!digestLlmInfo?.has_personal_key && digestLlmInfo?.has_household_key
                      ? `When set to Auto (Model default), inherits household default (${formatReasoningEffortLabel(digestLlmInfo.household_reasoning_effort)}). Pick any level to override safely without changing the household API key.`
                      : "Controls provider-native reasoning/thinking depth (DeepSeek thinking & reasoning_effort, OpenAI reasoning_effort, Anthropic/Gemini thinking budgets). Can also be overridden per Digest profile."}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  disabled={savingPersonalLlm}
                  className="px-5 py-2 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                >
                  {savingPersonalLlm ? "Saving…" : "Save AI Digest Provider"}
                </button>
                {digestLlmInfo?.has_personal_key && (
                  <button
                    type="button"
                    disabled={savingPersonalLlm}
                    onClick={handleClearPersonalLlmKey}
                    className="px-4 py-2 rounded-full border border-rose-500/40 text-rose-400 text-xs font-bold hover:bg-rose-500/10 disabled:opacity-50 cursor-pointer"
                  >
                    Remove Personal Key
                  </button>
                )}
              </div>
            </form>

            {/* AI Auto-Translation Preferences */}
            <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-bold xc-text flex items-center gap-1.5">
                  <Languages className="w-4 h-4 text-[#1d9bf0]" />
                  AI Auto-Translation
                </h3>
                <span
                  className={`text-xs font-bold ${
                    digestLlmInfo?.configured ? "text-emerald-400" : "text-amber-400"
                  }`}
                >
                  {digestLlmInfo?.configured
                    ? `Ready · ${digestLlmInfo.effective_provider} · ${digestLlmInfo.effective_model} · Reasoning: Off`
                    : "AI Digest key required"}
                </span>
              </div>

              <label className="flex items-center justify-between gap-3 cursor-pointer">
                <div>
                  <div className="text-sm font-semibold xc-text">Auto-Translate Allowed Posts</div>
                  <div className="text-xs xc-muted">
                    Automatically batch-translate visible, non-filtered posts outside your target language. Reuses your configured AI Digest LLM key with Reasoning forced Off and caches translations across your household in SQLite.
                  </div>
                </div>
                <input
                  id="auto-translate-toggle"
                  type="checkbox"
                  checked={Boolean(user.auto_translate)}
                  onChange={(e) => handleToggleReadingPref({ auto_translate: e.target.checked })}
                  className="accent-[#1d9bf0] w-4 h-4 shrink-0"
                />
              </label>

              <div className="pt-2 border-t xc-border flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                <div>
                  <label htmlFor="translate-target-lang" className="block text-sm font-semibold xc-text">
                    Target Language
                  </label>
                  <p className="text-xs xc-muted">
                    Posts already tagged in this language (and hidden/filtered posts) are skipped at $0.
                  </p>
                </div>
                <select
                  id="translate-target-lang"
                  value={normalizeTargetLang(user.translate_target_lang)}
                  onChange={(e) =>
                    handleToggleReadingPref({
                      translate_target_lang: e.target.value as TranslateTargetLang,
                    })
                  }
                  className="w-full sm:w-48 px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text shrink-0"
                >
                  {TRANSLATE_TARGET_LANGUAGES.map((lang) => (
                    <option key={lang.code} value={lang.code}>
                      {lang.label}
                    </option>
                  ))}
                </select>
              </div>

              {digestLlmInfo !== null && !digestLlmInfo.configured && (
                <div className="px-3 py-2 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs flex flex-wrap items-center justify-between gap-2">
                  <span>
                    Configure an AI Digest provider key above to activate automatic &amp; 1-click post translation.
                  </span>
                  <div className="flex items-center gap-3 shrink-0">
                    <a
                      href="#ai-digest-llm-settings"
                      className="font-bold text-[#1d9bf0] hover:underline"
                    >
                      AI Digest LLM ↑
                    </a>
                    {user.role === "admin" && (
                      <button
                        type="button"
                        onClick={() => {
                          setTab("admin");
                          setError(null);
                          setNotice(null);
                        }}
                        className="font-bold text-[#1d9bf0] hover:underline cursor-pointer"
                      >
                        Household Admin →
                      </button>
                    )}
                  </div>
                </div>
              )}
            </section>

            {/* Feed & Thread Reading Preferences */}
            <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <h3 className="text-sm font-bold xc-text">Timeline & Thread Preferences</h3>
              <label className="flex items-center justify-between gap-3 cursor-pointer">
                <div>
                  <div className="text-sm font-semibold xc-text">Infinite Scroll</div>
                  <div className="text-xs xc-muted">
                    Automatically load the next page as you scroll near the bottom of Home, Bookmarks, and Profile timelines (rate-limit protected).
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={user.infinite_scroll}
                  onChange={(e) => handleToggleReadingPref({ infinite_scroll: e.target.checked })}
                  className="accent-[#1d9bf0] w-4 h-4 shrink-0"
                />
              </label>

              <label className="flex items-center justify-between gap-3 cursor-pointer pt-2 border-t xc-border">
                <div>
                  <div className="text-sm font-semibold xc-text">Filter Comments & Replies</div>
                  <div className="text-xs xc-muted">
                    Apply your active Jev filters (including Vision on reply media) and local rules to thread replies. The focal post you opened always stays visible.
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={user.filter_comments}
                  onChange={(e) => handleToggleReadingPref({ filter_comments: e.target.checked })}
                  className="accent-[#1d9bf0] w-4 h-4 shrink-0"
                />
              </label>
            </section>
          </>
        )}

        {/* TAB 3: API TOKENS, MOBILE PWA INSTALL & ACCOUNT */}
        {tab === "account" && (
          <>
            {/* Mobile PWA Install Card */}
            <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-2.5">
              <div className="flex items-center justify-between gap-2">
                <h2 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
                  <Smartphone className="w-4 h-4 text-[#1d9bf0]" />
                  Install Clean-X Mobile App (PWA)
                </h2>
                {isStandalone && (
                  <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/15 text-emerald-400">
                    Installed
                  </span>
                )}
              </div>
              {isStandalone ? (
                <p className="text-xs xc-muted">
                  You are running Clean-X in standalone app mode.
                </p>
              ) : canPromptInstall ? (
                <div className="flex items-center justify-between gap-3">
                  <p className="text-xs xc-muted">
                    Install Clean-X on your home screen for full-screen standalone browsing.
                  </p>
                  <button
                    type="button"
                    onClick={() => onInstallApp()}
                    className="px-4 py-2 rounded-full bg-[#1d9bf0] text-white text-xs font-bold flex items-center gap-1.5 shrink-0 cursor-pointer"
                  >
                    <Download className="w-3.5 h-3.5" />
                    Install App
                  </button>
                </div>
              ) : (
                <p className="text-xs xc-muted leading-relaxed">
                  {isIos ? (
                    <>
                      On iOS Safari, tap the <strong>Share</strong> button in the toolbar and choose{" "}
                      <strong>Add to Home Screen</strong> to install Clean-X as a full-screen standalone app.
                    </>
                  ) : (
                    <>
                      Open Clean-X over HTTPS in Chrome/Brave on Android (or Safari on iOS → <strong>Share → Add to Home Screen</strong>) to install it as a standalone mobile app.
                    </>
                  )}
                </p>
              )}
            </section>

            {/* Personal API Tokens */}
            <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <div>
                <h2 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
                  <Link2 className="w-4 h-4 text-[#1d9bf0]" />
                  Personal API Tokens
                </h2>
                <p className="text-xs xc-muted mt-0.5">
                  Use Bearer tokens for <code className="xc-text">scripts/sync_brave_cookies.py</code> or external bots reading <code className="xc-text">GET /api/digest</code>.
                </p>
              </div>

              <form onSubmit={handleCreateToken} className="flex gap-2">
                <input
                  type="text"
                  required
                  value={newTokenName}
                  onChange={(e) => setNewTokenName(e.target.value)}
                  placeholder="Token name (e.g. brave-sync or x-digest)"
                  className="flex-1 px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text"
                />
                <button
                  type="submit"
                  className="px-4 py-2 rounded-full bg-[#1d9bf0] text-white text-xs font-bold cursor-pointer"
                >
                  Generate
                </button>
              </form>

              {revealedToken && (
                <div className="p-3 rounded-xl bg-amber-500/10 border border-amber-500/30 flex flex-col gap-1.5">
                  <div className="text-xs font-bold text-amber-300">
                    Copy your token now — it won’t be shown again:
                  </div>
                  <div className="flex items-center gap-2">
                    <code className="flex-1 text-xs font-mono xc-text break-all">{revealedToken}</code>
                    <button
                      type="button"
                      onClick={() => copyText(revealedToken, "new-tok")}
                      className="px-2.5 py-1 rounded-lg xc-bg border xc-border text-xs xc-text flex items-center gap-1 cursor-pointer"
                    >
                      {copiedId === "new-tok" ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                      Copy
                    </button>
                  </div>
                </div>
              )}

              <div className="flex flex-col gap-2">
                {tokens.map((t) => (
                  <div key={t.id} className="flex items-center justify-between gap-2 p-2.5 rounded-xl xc-bg border xc-border text-xs">
                    <div className="flex flex-wrap items-center gap-y-1 min-w-0">
                      <span className="font-bold xc-text">{t.name}</span>
                      <TokenScopeBadge scope={t.scope} />
                      <span className="ml-2 font-mono xc-muted">{t.token_prefix}…</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => handleRevokeToken(t.id)}
                      className="text-rose-400 hover:underline flex items-center gap-1 shrink-0 cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                      Revoke
                    </button>
                  </div>
                ))}
              </div>
            </section>

            {/* Change Password */}
            <form onSubmit={handleChangePassword} className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <h3 className="text-sm font-bold xc-text">Local Password</h3>
              {user.has_password && (
                <input
                  type="password"
                  required
                  value={currentPw}
                  onChange={(e) => setCurrentPw(e.target.value)}
                  placeholder="Current password"
                  className="px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text"
                />
              )}
              <input
                type="password"
                required
                minLength={8}
                value={newPw}
                onChange={(e) => setNewPw(e.target.value)}
                placeholder="New password (min 8 chars)"
                className="px-3 py-2 rounded-xl xc-bg border xc-border text-sm xc-text"
              />
              <button
                type="submit"
                className="self-start px-5 py-2 rounded-full border xc-border xc-hover text-xs font-bold xc-text cursor-pointer"
              >
                Update Password
              </button>
            </form>
          </>
        )}

        {/* TAB 4: HOUSEHOLD ADMIN */}
        {tab === "admin" && user.role === "admin" && (
          <>
            {/* Shared Household Jev Config */}
            <form onSubmit={handleSaveAdminJev} className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
                  <Shield className="w-4 h-4 text-[#1d9bf0]" />
                  Shared Household TypeSafe Jev
                </h2>
                <span className={`text-xs font-bold ${adminJevConfigured ? "text-emerald-400" : "text-amber-400"}`}>
                  {adminJevConfigured ? "Configured" : "Not set"}
                </span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="block text-[11px] font-semibold xc-muted mb-1">
                    Shared TypeSafe API Key
                  </label>
                  <input
                    type="password"
                    value={adminJevKey}
                    onChange={(e) => setAdminJevKey(e.target.value)}
                    placeholder={
                      adminHasDbKey
                        ? "•••••••• (saved)"
                        : adminHasEnvKey
                          ? "Set via TYPESAFE_API_KEY env"
                          : "ts_..."
                    }
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold xc-muted mb-1">
                    Household Model
                  </label>
                  <input
                    type="text"
                    value={adminJevModel}
                    onChange={(e) => setAdminJevModel(e.target.value)}
                    placeholder="jev-latest"
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text font-mono"
                  />
                </div>
                <div>
                  <label className="block text-[11px] font-semibold xc-muted mb-1">
                    Refresh Cooldown (s)
                  </label>
                  <input
                    type="number"
                    min={0}
                    max={3600}
                    value={adminCooldown}
                    onChange={(e) => setAdminCooldown(Number(e.target.value))}
                    placeholder="Cooldown (s)"
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text"
                  />
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                {householdUsage && (
                  <span className="text-xs xc-muted">
                    Household total: <strong className="xc-text">{householdUsage.api_calls}</strong> calls ·{" "}
                    <strong className="xc-text">{householdUsage.input_tokens.toLocaleString()}</strong> tokens ·{" "}
                    <strong className="text-emerald-400">{Math.round(householdUsage.cache_hit_rate * 100)}% cache hits</strong>
                  </span>
                )}
                <div className="flex items-center gap-2">
                  {adminHasDbKey && (
                    <button
                      type="button"
                      disabled={savingAdminJev}
                      onClick={handleClearAdminJevKey}
                      className="px-3.5 py-1.5 rounded-full border border-rose-500/40 text-rose-400 text-xs font-bold hover:bg-rose-500/10 disabled:opacity-50 cursor-pointer"
                    >
                      Remove Key
                    </button>
                  )}
                  <button
                    type="submit"
                    disabled={savingAdminJev}
                    className="px-4 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                  >
                    {savingAdminJev ? "Saving…" : "Save Shared Config"}
                  </button>
                </div>
              </div>
            </form>

            {/* Shared Household AI Digest LLM Config */}
            <form onSubmit={handleSaveAdminLlm} className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-extrabold xc-text flex items-center gap-1.5">
                  <Wand2 className="w-4 h-4 text-[#1d9bf0]" />
                  Shared Household AI Digest LLM
                </h2>
                <span className={`text-xs font-bold ${adminLlmConfigured ? "text-emerald-400" : "text-amber-400"}`}>
                  {adminLlmConfigured ? "Configured" : "Not set"}
                </span>
              </div>
              <p className="text-xs xc-muted">
                Default LLM provider for household AI-generated digests (OpenAI-compatible, DeepSeek, Anthropic, or Google Gemini). Keys are encrypted at rest with Fernet and never returned to the browser.
              </p>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="admin-llm-provider" className="block text-[11px] font-semibold xc-muted mb-1">
                    Provider
                  </label>
                  <select
                    id="admin-llm-provider"
                    value={adminLlmProvider}
                    onChange={(e) => handleAdminProviderChange(e.target.value as DigestLLMProvider)}
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text"
                  >
                    <option value="openai">OpenAI / OpenAI-Compatible</option>
                    <option value="deepseek">DeepSeek</option>
                    <option value="anthropic">Anthropic (Claude)</option>
                    <option value="gemini">Google Gemini</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="admin-llm-key" className="block text-[11px] font-semibold xc-muted mb-1">
                    Shared LLM API Key
                  </label>
                  <input
                    id="admin-llm-key"
                    type="password"
                    value={adminLlmKey}
                    onChange={(e) => setAdminLlmKey(e.target.value)}
                    placeholder={
                      adminLlmHasDbKey
                        ? "•••••••• (saved)"
                        : adminLlmHasEnvKey
                          ? "Set via DIGEST_LLM_API_KEY env"
                          : "sk-... / sk-ant-... / AIza..."
                    }
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text font-mono"
                  />
                </div>
                <div>
                  <label htmlFor="admin-llm-model" className="block text-[11px] font-semibold xc-muted mb-1">
                    Model
                  </label>
                  <input
                    id="admin-llm-model"
                    type="text"
                    value={adminLlmModel}
                    onChange={(e) => setAdminLlmModel(e.target.value)}
                    placeholder={modelPlaceholderForProvider(adminLlmProvider)}
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text font-mono"
                  />
                  {adminLlmProvider === "deepseek" && (
                    <p className="text-[11px] xc-muted mt-1 leading-snug">
                      Use <code className="xc-text">deepseek-flash</code> for fast, low-cost digests or{" "}
                      <code className="xc-text">deepseek-v4-pro</code> for flagship reasoning (legacy{" "}
                      <code className="xc-text">deepseek-chat</code>/<code className="xc-text">deepseek-reasoner</code>{" "}
                      were retired).
                    </p>
                  )}
                </div>
                <div>
                  <label htmlFor="admin-llm-base-url" className="block text-[11px] font-semibold xc-muted mb-1">
                    Base URL (DeepSeek / OpenRouter / Groq / Ollama)
                  </label>
                  <input
                    id="admin-llm-base-url"
                    type="text"
                    value={adminLlmBaseUrl}
                    onChange={(e) => setAdminLlmBaseUrl(e.target.value)}
                    placeholder={baseUrlPlaceholderForProvider(adminLlmProvider)}
                    className="w-full px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text font-mono"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label htmlFor="admin-llm-reasoning" className="block text-[11px] font-semibold xc-muted mb-1">
                    Reasoning Level (Household Default)
                  </label>
                  <select
                    id="admin-llm-reasoning"
                    value={adminLlmReasoning}
                    onChange={(e) => setAdminLlmReasoning(e.target.value as DigestReasoningEffort)}
                    className="w-full sm:max-w-xs px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text"
                  >
                    {REASONING_LEVEL_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                  <p className="text-[11px] xc-muted mt-1">
                    Default reasoning depth for all household members (members can override personally or per Digest profile).
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-end gap-2">
                {adminLlmHasDbKey && (
                  <button
                    type="button"
                    disabled={savingAdminLlm}
                    onClick={handleClearAdminLlmKey}
                    className="px-3.5 py-1.5 rounded-full border border-rose-500/40 text-rose-400 text-xs font-bold hover:bg-rose-500/10 disabled:opacity-50 cursor-pointer"
                  >
                    Remove Key
                  </button>
                )}
                <button
                  type="submit"
                  disabled={savingAdminLlm}
                  className="px-4 py-1.5 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white text-xs font-bold disabled:opacity-50 cursor-pointer"
                >
                  {savingAdminLlm ? "Saving…" : "Save Shared AI Digest LLM"}
                </button>
              </div>
            </form>

            {/* Invites */}
            <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <div className="flex items-center justify-between">
                <h3 className="text-sm font-extrabold xc-text">Single-Use Household Invites</h3>
                <button
                  type="button"
                  onClick={handleCreateInvite}
                  className="px-3.5 py-1.5 rounded-full bg-[#1d9bf0] text-white text-xs font-bold cursor-pointer"
                >
                  + Generate Invite Link
                </button>
              </div>
              {invites.length === 0 ? (
                <p className="text-xs xc-muted">No invite links generated yet.</p>
              ) : (
                <div className="flex flex-col gap-2">
                  {invites.map((inv) => (
                    <div key={inv.id} className="p-2.5 rounded-xl xc-bg border xc-border flex items-center justify-between gap-2 text-xs">
                      <div className="min-w-0">
                        <div className="font-mono xc-text truncate">{inv.invite_url}</div>
                        <div className="text-[11px] xc-muted">
                          Role: {inv.role} · {inv.used_by ? "Used" : `Expires ${inv.expires_at.slice(0, 10)}`}
                        </div>
                      </div>
                      {!inv.used_by && (
                        <button
                          type="button"
                          onClick={() => copyText(inv.invite_url, inv.id)}
                          className="px-2.5 py-1 rounded-lg border xc-border xc-hover xc-text shrink-0 cursor-pointer"
                        >
                          {copiedId === inv.id ? "Copied" : "Copy"}
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>

            {/* Household Users */}
            <section className="p-4 rounded-2xl border xc-border xc-elevated flex flex-col gap-3">
              <h3 className="text-sm font-extrabold xc-text">Household Members ({householdUsers.length})</h3>
              <div className="flex flex-col gap-2">
                {householdUsers.map((u) => (
                  <div key={u.id} className="p-3 rounded-xl xc-bg border xc-border flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div>
                      <div className="font-bold xc-text">
                        {u.display_name} <span className="xc-muted font-normal">@{u.username}</span>
                        <span className="ml-2 px-1.5 py-0.5 rounded bg-[#1d9bf0]/15 text-[#1d9bf0] text-[10px] uppercase font-bold">
                          {u.role}
                        </span>
                      </div>
                      <div className="text-[11px] xc-muted mt-0.5">
                        {u.x_screen_name ? `X: @${u.x_screen_name}` : "X not linked"} · {u.stats.filters_count} filters ·{" "}
                        {u.stats.jev_api_calls} Jev calls ({u.stats.jev_cache_hits} cache hits)
                      </div>
                    </div>
                    {u.id !== user.id && (
                      <button
                        type="button"
                        onClick={async () => {
                          await api.adminUpdateUser(u.id, { is_active: !u.is_active });
                          await loadAdminData();
                        }}
                        className={`px-3 py-1 rounded-full text-xs font-bold border cursor-pointer ${
                          u.is_active
                            ? "border-rose-500/40 text-rose-400 hover:bg-rose-500/10"
                            : "border-emerald-500/40 text-emerald-400 hover:bg-emerald-500/10"
                        }`}
                      >
                        {u.is_active ? "Deactivate" : "Reactivate"}
                      </button>
                    )}
                  </div>
                ))}
              </div>

              {/* Create User Directly */}
              <form onSubmit={handleAdminCreateUser} className="pt-3 border-t xc-border grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <input
                  type="text"
                  required
                  value={newUser.username}
                  onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                  placeholder="New username"
                  className="px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text"
                />
                <input
                  type="text"
                  value={newUser.display_name}
                  onChange={(e) => setNewUser({ ...newUser, display_name: e.target.value })}
                  placeholder="Display name"
                  className="px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text"
                />
                <input
                  type="password"
                  required
                  minLength={8}
                  value={newUser.password}
                  onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                  placeholder="Temporary password (min 8 chars)"
                  className="px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text"
                />
                <div className="flex gap-2">
                  <select
                    value={newUser.role}
                    onChange={(e) => setNewUser({ ...newUser, role: e.target.value as "admin" | "member" })}
                    className="px-3 py-2 rounded-xl xc-bg border xc-border text-xs xc-text"
                  >
                    <option value="member">Member</option>
                    <option value="admin">Admin</option>
                  </select>
                  <button
                    type="submit"
                    className="flex-1 px-4 py-2 rounded-full bg-[var(--text-primary)] text-[var(--bg-primary)] text-xs font-extrabold cursor-pointer"
                  >
                    Add Member
                  </button>
                </div>
              </form>
            </section>
          </>
        )}
      </div>
    </div>
  );
};
