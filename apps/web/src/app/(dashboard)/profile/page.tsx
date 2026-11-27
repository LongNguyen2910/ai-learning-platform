"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import {
  ArrowLeft,
  Sparkles,
  Calendar,
  Clock,
  BookOpen,
  FileText,
  Network,
  CheckCircle2,
  Lock,
  Eye,
  EyeOff,
  Check,
  AlertCircle,
  Loader2,
  ShieldCheck,
  Pencil,
  Flame,
  Trophy,
  RefreshCw,
  MessageSquare,
  HelpCircle,
  Layers,
  ScanText,
} from "lucide-react"
import {
  fetchUserProfile,
  fetchTodayTokenUsage,
  updateUserProfile,
  uploadUserAvatar,
  changeUserPassword,
  resolveAvatarUrl,
  type TodayTokenUsageResponse,
  type TokenUsageFeatureKey,
  type UserProfileResponse,
} from "@/lib/api/profile"
import { fetchDocuments, type DocumentItem } from "@/lib/api/documents"
import { fetchSubjects, fetchRoadmaps, type SubjectItem, type RoadmapItem } from "@/lib/api/roadmaps"
import { DailyStreakModal } from "@/components/dashboard/daily-streak-modal"
import {
  getActiveMilestoneTier,
  getNextMilestoneTier,
  STREAK_MILESTONES,
} from "@/lib/streak-milestones"

function formatResetCountdown(
  resetsAtIso: string | undefined,
  nowMs: number
): string {
  if (!resetsAtIso) return "Resets at 00:00 UTC"
  const targetMs = new Date(resetsAtIso).getTime()
  if (!Number.isFinite(targetMs)) return "Resets at 00:00 UTC"
  const diffMinutes = Math.max(0, Math.floor((targetMs - nowMs) / 60_000))
  const hours = Math.floor(diffMinutes / 60)
  const minutes = diffMinutes % 60
  return `Resets in ${hours}h ${minutes}m · 00:00 UTC`
}

const FEATURE_ICON_MAP: Record<
  TokenUsageFeatureKey,
  React.ComponentType<{ className?: string }>
> = {
  chat: MessageSquare,
  quiz: HelpCircle,
  flashcards: Layers,
  roadmap: Network,
  ocr: ScanText,
}

export default function ProfilePage() {
  const router = useRouter()

  // Profile data & loading
  const [profile, setProfile] = React.useState<UserProfileResponse | null>(null)
  const [isLoadingProfile, setIsLoadingProfile] = React.useState(true)
  const [loadError, setLoadError] = React.useState<string | null>(null)

  // Avatar upload state
  const avatarInputRef = React.useRef<HTMLInputElement>(null)
  const [isUploadingAvatar, setIsUploadingAvatar] = React.useState(false)
  const [avatarErrorMsg, setAvatarErrorMsg] = React.useState<string | null>(null)

  // Learning stats
  const [documents, setDocuments] = React.useState<DocumentItem[]>([])
  const [subjects, setSubjects] = React.useState<SubjectItem[]>([])
  const [roadmaps, setRoadmaps] = React.useState<RoadmapItem[]>([])

  // Personal Info Form State
  const [fullName, setFullName] = React.useState("")
  const [isSavingProfile, setIsSavingProfile] = React.useState(false)
  const [profileSuccessMsg, setProfileSuccessMsg] = React.useState<string | null>(null)
  const [profileErrorMsg, setProfileErrorMsg] = React.useState<string | null>(null)

  // Password Form State
  const [currentPassword, setCurrentPassword] = React.useState("")
  const [newPassword, setNewPassword] = React.useState("")
  const [confirmPassword, setConfirmPassword] = React.useState("")
  const [showCurrentPass, setShowCurrentPass] = React.useState(false)
  const [showNewPass, setShowNewPass] = React.useState(false)
  const [showConfirmPass, setShowConfirmPass] = React.useState(false)
  const [isChangingPass, setIsChangingPass] = React.useState(false)
  const [passwordSuccessMsg, setPasswordSuccessMsg] = React.useState<string | null>(null)
  const [passwordErrorMsg, setPasswordErrorMsg] = React.useState<string | null>(null)

  // Streak & Milestone Rewards State
  const [streakModalOpen, setStreakModalOpen] = React.useState(false)
  const [equippingDays, setEquippingDays] = React.useState<number | null>(null)
  const [streakRewardError, setStreakRewardError] = React.useState<string | null>(null)

  // Daily AI Token Usage State
  const [tokenUsage, setTokenUsage] = React.useState<TodayTokenUsageResponse | null>(null)
  const [tokenUsageError, setTokenUsageError] = React.useState<string | null>(null)
  const [isRefreshingUsage, setIsRefreshingUsage] = React.useState(false)
  const [nowMs, setNowMs] = React.useState(() => Date.now())

  React.useEffect(() => {
    const timer = setInterval(() => {
      setNowMs(Date.now())
    }, 60_000)
    return () => clearInterval(timer)
  }, [])

  // Initial Data Load
  React.useEffect(() => {
    let cancelled = false

    const loadData = async () => {
      setIsLoadingProfile(true)
      setLoadError(null)
      setTokenUsageError(null)

      try {
        const [userRes, usageRes, docsRes, subjsRes, rdmsRes] = await Promise.all([
          fetchUserProfile(),
          fetchTodayTokenUsage()
            .then((data) => ({ ok: true as const, data }))
            .catch((err) => ({ ok: false as const, err })),
          fetchDocuments().catch(() => []),
          fetchSubjects().catch(() => []),
          fetchRoadmaps().catch(() => []),
        ])

        if (!cancelled) {
          setProfile(userRes)
          setFullName(userRes.full_name || "")
          if (usageRes.ok) {
            setTokenUsage(usageRes.data)
          } else {
            setTokenUsageError(
              usageRes.err instanceof Error
                ? usageRes.err.message
                : "Could not load detailed usage breakdown."
            )
          }
          setDocuments(docsRes)
          setSubjects(subjsRes)
          setRoadmaps(rdmsRes)

          // Sync into localStorage
          localStorage.setItem("auth_user", JSON.stringify(userRes))
        }
      } catch (err) {
        if (!cancelled) {
          setLoadError(
            err instanceof Error ? err.message : "Failed to load profile data."
          )
        }
      } finally {
        if (!cancelled) {
          setIsLoadingProfile(false)
        }
      }
    }

    void loadData()
    return () => {
      cancelled = true
    }
  }, [])

  const handleRefreshTokenUsage = async () => {
    if (isRefreshingUsage) return
    setIsRefreshingUsage(true)
    setTokenUsageError(null)
    try {
      const [userRes, usageRes] = await Promise.all([
        fetchUserProfile(),
        fetchTodayTokenUsage(),
      ])
      setProfile(userRes)
      setTokenUsage(usageRes)
      localStorage.setItem("auth_user", JSON.stringify(userRes))
    } catch (err) {
      setTokenUsageError(
        err instanceof Error ? err.message : "Failed to refresh token usage."
      )
    } finally {
      setIsRefreshingUsage(false)
    }
  }

  // Handle Equip Milestone Reward
  const handleEquipMilestone = async (days: number) => {
    if (!profile || (profile.longest_streak ?? 0) < days) return
    setStreakRewardError(null)
    setEquippingDays(days)
    try {
      const updated = await updateUserProfile({ equipped_milestone: days })
      setProfile(updated)
      localStorage.setItem("auth_user", JSON.stringify(updated))
      window.dispatchEvent(new Event("auth-user-updated"))
    } catch (err) {
      setStreakRewardError(
        err instanceof Error ? err.message : "Could not equip milestone reward."
      )
    } finally {
      setEquippingDays(null)
    }
  }

  // Handle Avatar Upload
  const handleAvatarFileChange = async (
    e: React.ChangeEvent<HTMLInputElement>
  ) => {
    const file = e.target.files?.[0]
    e.target.value = ""
    if (!file) return

    setAvatarErrorMsg(null)
    if (!file.type.startsWith("image/")) {
      setAvatarErrorMsg("Please select a valid image file (PNG, JPG, WEBP, GIF).")
      return
    }
    if (file.size > 5 * 1024 * 1024) {
      setAvatarErrorMsg("Image size must not exceed 5 MB.")
      return
    }

    setIsUploadingAvatar(true)
    try {
      const updated = await uploadUserAvatar(file)
      setProfile(updated)
      localStorage.setItem("auth_user", JSON.stringify(updated))
      window.dispatchEvent(new Event("auth-user-updated"))
    } catch (err) {
      setAvatarErrorMsg(
        err instanceof Error ? err.message : "Failed to upload avatar."
      )
    } finally {
      setIsUploadingAvatar(false)
    }
  }

  // Handle Update Profile Name
  const handleUpdateProfile = async (e: React.FormEvent) => {
    e.preventDefault()
    setProfileErrorMsg(null)
    setProfileSuccessMsg(null)

    const trimmed = fullName.trim()
    setIsSavingProfile(true)

    try {
      const updated = await updateUserProfile({ full_name: trimmed || null })
      setProfile(updated)
      setFullName(updated.full_name || "")
      localStorage.setItem("auth_user", JSON.stringify(updated))
      window.dispatchEvent(new Event("auth-user-updated"))
      setProfileSuccessMsg("Profile updated successfully.")
      setTimeout(() => setProfileSuccessMsg(null), 3000)
    } catch (err) {
      setProfileErrorMsg(
        err instanceof Error ? err.message : "Could not update profile name."
      )
    } finally {
      setIsSavingProfile(false)
    }
  }

  // Handle Change Password
  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    setPasswordErrorMsg(null)
    setPasswordSuccessMsg(null)

    if (newPassword.length < 8) {
      setPasswordErrorMsg("New password must be at least 8 characters.")
      return
    }

    if (newPassword !== confirmPassword) {
      setPasswordErrorMsg("Confirmation password does not match.")
      return
    }

    if (currentPassword === newPassword) {
      setPasswordErrorMsg("New password must be different from current password.")
      return
    }

    setIsChangingPass(true)
    try {
      await changeUserPassword({
        current_password: currentPassword,
        new_password: newPassword,
      })
      setPasswordSuccessMsg("Password changed successfully.")
      setCurrentPassword("")
      setNewPassword("")
      setConfirmPassword("")
      setTimeout(() => setPasswordSuccessMsg(null), 3500)
    } catch (err) {
      setPasswordErrorMsg(
        err instanceof Error ? err.message : "Failed to change password."
      )
    } finally {
      setIsChangingPass(false)
    }
  }

  // Token Metrics Calculation
  const rawLimit = tokenUsage?.daily_token_limit ?? profile?.daily_token_limit ?? 50000
  const isUnlimited = tokenUsage?.is_unlimited ?? rawLimit === 0
  const dailyLimit = isUnlimited ? 0 : rawLimit
  const usedToday = tokenUsage?.used_today ?? profile?.used_token_today ?? 0
  const remainingTokens = isUnlimited
    ? 0
    : (tokenUsage?.remaining_today ?? Math.max(0, dailyLimit - usedToday))
  const quotaPercent = isUnlimited
    ? 0
    : (tokenUsage?.quota_percent ??
      (dailyLimit > 0 ? Math.min(100, Math.round((usedToday / dailyLimit) * 100)) : 0))
  const isQuotaReached = !isUnlimited && dailyLimit > 0 && usedToday >= dailyLimit
  const inputTokensToday = tokenUsage?.input_tokens_today ?? 0
  const outputTokensToday = tokenUsage?.output_tokens_today ?? 0
  const totalTokensToday = tokenUsage?.total_tokens_today ?? usedToday
  const quotaBreakdownItems = (tokenUsage?.breakdown ?? []).filter(
    (item) => item.counts_toward_quota
  )
  const ocrBreakdownItem =
    (tokenUsage?.breakdown ?? []).find((item) => !item.counts_toward_quota) ?? null

  // Completed Roadmaps count
  const completedRoadmapsCount = React.useMemo(() => {
    return roadmaps.filter(
      (r) => r.status === "completed" || (r.progress_percentage || 0) >= 100
    ).length
  }, [roadmaps])

  const displayName = profile?.full_name?.trim() || profile?.email?.split("@")[0] || "User"
  const resolvedAvatarUrl = resolveAvatarUrl(profile?.avatar_url)
  const memberSince = profile?.created_at
    ? new Date(profile.created_at).toLocaleDateString("en-US", {
        month: "short",
        year: "numeric",
      })
    : "Recently"

  // Streak & Milestone Calculations
  const currentStreak = profile?.current_streak ?? 0
  const longestStreak = profile?.longest_streak ?? 0
  const totalCheckinDays = profile?.total_checkin_days ?? 0
  const activeTier = getActiveMilestoneTier(
    longestStreak,
    profile?.equipped_milestone
  )
  const nextTier = getNextMilestoneTier(longestStreak)
  const milestoneTarget = nextTier ? nextTier.days : 30
  const milestoneProgressPercent = Math.min(
    100,
    Math.round((Math.min(longestStreak, milestoneTarget) / milestoneTarget) * 100)
  )

  if (isLoadingProfile) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center min-h-[500px] text-slate-400 gap-3">
        <Loader2 className="h-6 w-6 animate-spin text-[#0A77FF]" />
        <p className="text-xs font-medium">Loading account profile...</p>
      </div>
    )
  }

  if (loadError) {
    return (
      <div className="max-w-xl mx-auto mt-12 p-6 rounded-2xl border border-rose-200 dark:border-rose-900/60 bg-white dark:bg-slate-900 text-center space-y-4">
        <AlertCircle className="h-8 w-8 text-rose-500 mx-auto" />
        <h2 className="text-base font-semibold text-slate-900 dark:text-white">
          Could not load profile
        </h2>
        <p className="text-xs text-slate-500 dark:text-slate-400">{loadError}</p>
        <button
          type="button"
          onClick={() => router.push("/dashboard")}
          className="h-9 px-4 rounded-xl bg-slate-900 dark:bg-white text-white dark:text-slate-900 text-xs font-semibold cursor-pointer"
        >
          Return to Dashboard
        </button>
      </div>
    )
  }

  return (
    <div className="flex-1 overflow-y-auto px-6 py-8 bg-[#F8FAFC] dark:bg-slate-950">
      <div className="max-w-6xl mx-auto space-y-6">
        {/* Navigation Bar & Header */}
        <div className="space-y-3 border-b border-slate-200/80 dark:border-slate-800/80 pb-5">
          <Link
            href="/dashboard"
            className="inline-flex items-center gap-2 text-xs font-medium text-slate-500 hover:text-slate-900 dark:text-slate-400 dark:hover:text-white transition-colors cursor-pointer group"
          >
            <ArrowLeft className="h-3.5 w-3.5 transition-transform group-hover:-translate-x-0.5" />
            <span>Back to Dashboard</span>
          </Link>

          <div>
            <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">
              Account Profile
            </h1>
            <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 mt-0.5">
              Manage your personal credentials, AI generation quota, and learning statistics.
            </p>
          </div>
        </div>

        {/* Asymmetric Bento Grid Layout */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* LEFT COLUMN (4 cols): Identity Card & Daily AI Quota */}
          <div className="lg:col-span-4 space-y-5">
            {/* 1. Identity Card */}
            <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-6 shadow-2xs space-y-5">
              <div className="flex items-center gap-4">
                <input
                  ref={avatarInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp,image/gif"
                  onChange={handleAvatarFileChange}
                  className="hidden"
                />
                <button
                  type="button"
                  onClick={() => avatarInputRef.current?.click()}
                  disabled={isUploadingAvatar}
                  title="Upload new profile picture"
                  aria-label="Upload new profile picture"
                  className={`group relative h-16 w-16 rounded-2xl bg-[#0A77FF] text-white flex items-center justify-center font-bold text-2xl shadow-xs shrink-0 select-none overflow-hidden cursor-pointer focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A77FF] focus-visible:ring-offset-2 ${
                    activeTier ? activeTier.previewRingClass : ""
                  }`}
                >
                  {resolvedAvatarUrl ? (
                    <img
                      src={resolvedAvatarUrl}
                      alt={displayName}
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <span>{displayName.charAt(0).toUpperCase()}</span>
                  )}

                  {/* Pencil Hover Overlay */}
                  <div
                    className={`absolute inset-0 bg-slate-900/55 backdrop-blur-[1px] flex items-center justify-center transition-opacity duration-150 ${
                      isUploadingAvatar
                        ? "opacity-100"
                        : "opacity-0 group-hover:opacity-100"
                    }`}
                  >
                    {isUploadingAvatar ? (
                      <Loader2 className="h-5 w-5 text-white animate-spin" />
                    ) : (
                      <Pencil className="h-5 w-5 text-white stroke-[2]" />
                    )}
                  </div>
                </button>

                <div className="min-w-0 flex-1">
                  <h2 className="text-base font-bold text-slate-900 dark:text-white truncate">
                    {displayName}
                  </h2>
                  <p className="text-xs text-slate-400 dark:text-slate-500 truncate mt-0.5">
                    {profile?.email}
                  </p>
                  <div className="mt-2 flex items-center gap-2 flex-wrap">
                    <span className="rounded-md bg-slate-100 dark:bg-slate-800 px-2 py-0.5 text-[10px] font-mono font-semibold uppercase tracking-wider text-slate-600 dark:text-slate-300 border border-slate-200/60 dark:border-slate-700">
                      {profile?.role || "Member"}
                    </span>
                    <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                    <span className="text-[11px] font-medium text-emerald-600 dark:text-emerald-400">
                      Active
                    </span>
                  </div>
                  {activeTier && (
                    <div className="mt-2">
                      <span
                        className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[10px] font-semibold ${activeTier.badgeClass}`}
                      >
                        <activeTier.icon className="h-3 w-3 stroke-[2]" />
                        <span>{activeTier.title}</span>
                      </span>
                    </div>
                  )}
                </div>
              </div>

              {avatarErrorMsg && (
                <div className="rounded-lg border border-rose-200 dark:border-rose-900/60 bg-rose-50/80 dark:bg-rose-950/40 px-3 py-2 text-xs text-rose-600 dark:text-rose-400 flex items-start gap-2">
                  <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                  <span>{avatarErrorMsg}</span>
                </div>
              )}

              <div className="pt-4 border-t border-slate-100 dark:border-slate-800/80 text-xs text-slate-500 dark:text-slate-400 flex items-center gap-2">
                <Calendar className="h-4 w-4 text-slate-400 shrink-0" />
                <span>Member since {memberSince}</span>
              </div>
            </div>

            {/* 2. Daily AI Token Quota Card */}
            <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-6 shadow-2xs space-y-4">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <div className="h-7 w-7 rounded-lg bg-[#0A77FF]/10 dark:bg-[#0A77FF]/20 text-[#0A77FF] dark:text-sky-400 flex items-center justify-center">
                    <Sparkles className="h-3.5 w-3.5 stroke-[2]" />
                  </div>
                  <h3 className="text-xs font-semibold text-slate-900 dark:text-white">
                    Daily AI Quota
                  </h3>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    disabled={isRefreshingUsage}
                    onClick={() => void handleRefreshTokenUsage()}
                    title="Refresh daily AI usage"
                    aria-label="Refresh daily AI usage"
                    className="h-6 w-6 rounded-md text-slate-400 hover:text-slate-700 hover:bg-slate-100 dark:hover:text-slate-200 dark:hover:bg-slate-800 flex items-center justify-center transition-colors cursor-pointer disabled:opacity-50"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${isRefreshingUsage ? "animate-spin" : ""}`}
                    />
                  </button>
                  {isUnlimited ? (
                    <span className="rounded-md bg-emerald-50 dark:bg-emerald-950/60 border border-emerald-200/80 dark:border-emerald-900/60 px-1.5 py-0.5 text-[10px] font-mono font-semibold text-emerald-700 dark:text-emerald-300">
                      Unlimited
                    </span>
                  ) : (
                    <span
                      className={`text-xs font-mono font-semibold tabular-nums ${
                        quotaPercent > 90
                          ? "text-rose-600 dark:text-rose-400"
                          : quotaPercent > 70
                            ? "text-amber-600 dark:text-amber-400"
                            : "text-slate-700 dark:text-slate-300"
                      }`}
                    >
                      {quotaPercent}%
                    </span>
                  )}
                </div>
              </div>

              {/* Progress Bar */}
              <div className="space-y-1.5">
                {!isUnlimited && (
                  <div className="h-2 w-full rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                    <div
                      style={{ width: `${quotaPercent}%` }}
                      className={`h-full transition-all duration-300 ${
                        quotaPercent > 90
                          ? "bg-rose-500"
                          : quotaPercent > 70
                            ? "bg-amber-500"
                            : "bg-[#0A77FF]"
                      }`}
                    />
                  </div>
                )}
                <div className="flex items-center justify-between text-[11px] font-mono text-slate-400 dark:text-slate-500 tabular-nums">
                  <span>{usedToday.toLocaleString()} used</span>
                  <span>
                    {isUnlimited
                      ? "No daily cap"
                      : `${dailyLimit.toLocaleString()} limit`}
                  </span>
                </div>
              </div>

              {isQuotaReached && (
                <div
                  role="alert"
                  className="rounded-xl border border-rose-200 dark:border-rose-900/60 bg-rose-50/80 dark:bg-rose-950/40 px-3 py-2 text-[11px] text-rose-700 dark:text-rose-300 flex items-start gap-2"
                >
                  <AlertCircle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                  <span>
                    Daily limit reached. Interactive AI features pause until 00:00 UTC.
                  </span>
                </div>
              )}

              {/* Quota Telemetry Details */}
              <div className="rounded-xl bg-slate-50 dark:bg-slate-950/70 border border-slate-200/60 dark:border-slate-800/80 p-3 space-y-2 text-xs">
                <div className="flex items-center justify-between">
                  <span className="text-slate-500 dark:text-slate-400">
                    Tokens Remaining
                  </span>
                  <span className="font-mono font-semibold text-slate-800 dark:text-slate-200 tabular-nums">
                    {isUnlimited ? "Unlimited" : remainingTokens.toLocaleString()}
                  </span>
                </div>
                <div className="flex items-center justify-between text-[11px]">
                  <span className="text-slate-500 dark:text-slate-400">
                    Input / Output
                  </span>
                  <span className="font-mono text-slate-700 dark:text-slate-300 tabular-nums">
                    {inputTokensToday.toLocaleString()} in ·{" "}
                    {outputTokensToday.toLocaleString()} out
                  </span>
                </div>
                <div className="flex items-center justify-between pt-1.5 border-t border-slate-200/40 dark:border-slate-800/60 text-[11px] text-slate-400">
                  <span className="flex items-center gap-1">
                    <Clock className="h-3 w-3" />
                    <span>Quota Cycle</span>
                  </span>
                  <span className="font-mono tabular-nums">
                    {formatResetCountdown(tokenUsage?.resets_at, nowMs)}
                  </span>
                </div>
              </div>

              {/* Today's Usage Breakdown */}
              <div className="pt-1 space-y-2.5">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                    Today&apos;s Usage
                  </span>
                  <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400 tabular-nums">
                    {totalTokensToday.toLocaleString()} total
                  </span>
                </div>

                {tokenUsageError && !tokenUsage ? (
                  <div className="rounded-xl border border-slate-200/70 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/60 p-3 text-[11px] text-slate-500 dark:text-slate-400 flex items-center justify-between gap-2">
                    <span className="truncate">{tokenUsageError}</span>
                    <button
                      type="button"
                      onClick={() => void handleRefreshTokenUsage()}
                      className="text-[#0A77FF] font-semibold hover:underline shrink-0 cursor-pointer"
                    >
                      Retry
                    </button>
                  </div>
                ) : quotaBreakdownItems.length === 0 ? (
                  <div className="space-y-2 animate-pulse">
                    {Array.from({ length: 4 }).map((_, idx) => (
                      <div
                        key={idx}
                        className="h-6 rounded-lg bg-slate-100 dark:bg-slate-800/60"
                      />
                    ))}
                  </div>
                ) : (
                  <div className="space-y-2.5">
                    {quotaBreakdownItems.map((item) => {
                      const FeatureIcon = FEATURE_ICON_MAP[item.key]
                      const sharePct =
                        usedToday > 0
                          ? Math.min(100, Math.round((item.tokens / usedToday) * 100))
                          : 0
                      return (
                        <div key={item.key} className="space-y-1">
                          <div className="flex items-center justify-between gap-2 text-[11px]">
                            <span className="flex items-center gap-1.5 text-slate-700 dark:text-slate-300 font-medium min-w-0 truncate">
                              <FeatureIcon className="h-3.5 w-3.5 text-slate-400 shrink-0" />
                              <span className="truncate">{item.label}</span>
                            </span>
                            <span className="font-mono tabular-nums text-slate-700 dark:text-slate-300 shrink-0">
                              <span className="font-semibold">
                                {item.tokens.toLocaleString()}
                              </span>
                              <span className="text-slate-400 dark:text-slate-500">
                                {" "}
                                · {item.requests_count}x
                              </span>
                            </span>
                          </div>
                          <div className="h-1 w-full rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                            <div
                              style={{ width: `${sharePct}%` }}
                              className="h-full rounded-full bg-[#0A77FF]/80 transition-all duration-300"
                            />
                          </div>
                        </div>
                      )
                    })}

                    {ocrBreakdownItem && (
                      <div className="pt-2 border-t border-slate-100 dark:border-slate-800/80 flex items-center justify-between gap-2 text-[11px]">
                        <span className="flex items-center gap-1.5 text-slate-600 dark:text-slate-400 min-w-0">
                          <ScanText className="h-3.5 w-3.5 text-slate-400 shrink-0" />
                          <span className="truncate">{ocrBreakdownItem.label}</span>
                          <span className="rounded bg-slate-100 dark:bg-slate-800 px-1.5 py-0.5 text-[9px] font-semibold text-slate-500 dark:text-slate-400 shrink-0">
                            Quota Exempt
                          </span>
                        </span>
                        <span className="font-mono tabular-nums text-slate-600 dark:text-slate-400 shrink-0">
                          <span className="font-semibold">
                            {ocrBreakdownItem.tokens.toLocaleString()}
                          </span>
                          <span className="text-slate-400 dark:text-slate-500">
                            {" "}
                            · {ocrBreakdownItem.requests_count}x
                          </span>
                        </span>
                      </div>
                    )}

                    {totalTokensToday === 0 && (
                      <p className="text-[11px] text-slate-400 dark:text-slate-500 pt-0.5">
                        No AI usage recorded today yet.
                      </p>
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>

          {/* RIGHT COLUMN (8 cols): Learning Snapshot & Forms */}
          <div className="lg:col-span-8 space-y-6">
            {/* 3. Learning Telemetry 4-KPI Strip */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-4 shadow-2xs">
                <div className="flex items-center gap-2 text-slate-400 text-xs">
                  <BookOpen className="h-4 w-4 text-[#0A77FF]" />
                  <span>Subjects</span>
                </div>
                <p className="mt-2 text-xl font-bold font-mono text-slate-900 dark:text-white tabular-nums">
                  {subjects.length}
                </p>
                <p className="text-[11px] text-slate-400 mt-0.5">Enrolled courses</p>
              </div>

              <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-4 shadow-2xs">
                <div className="flex items-center gap-2 text-slate-400 text-xs">
                  <FileText className="h-4 w-4 text-[#0A77FF]" />
                  <span>Documents</span>
                </div>
                <p className="mt-2 text-xl font-bold font-mono text-slate-900 dark:text-white tabular-nums">
                  {documents.length}
                </p>
                <p className="text-[11px] text-slate-400 mt-0.5">Uploaded books & slides</p>
              </div>

              <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-4 shadow-2xs">
                <div className="flex items-center gap-2 text-slate-400 text-xs">
                  <Network className="h-4 w-4 text-[#0A77FF]" />
                  <span>Roadmaps</span>
                </div>
                <p className="mt-2 text-xl font-bold font-mono text-slate-900 dark:text-white tabular-nums">
                  {roadmaps.length}
                </p>
                <p className="text-[11px] text-slate-400 mt-0.5">Active curriculum plans</p>
              </div>

              <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-4 shadow-2xs">
                <div className="flex items-center gap-2 text-slate-400 text-xs">
                  <CheckCircle2 className="h-4 w-4 text-emerald-500" />
                  <span>Completed</span>
                </div>
                <p className="mt-2 text-xl font-bold font-mono text-slate-900 dark:text-white tabular-nums">
                  {completedRoadmapsCount}
                </p>
                <p className="text-[11px] text-slate-400 mt-0.5">Completed roadmaps</p>
              </div>
            </div>

            {/* 3B. Login Streak & Milestone Rewards Card */}
            <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-6 shadow-2xs space-y-5">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <div className="h-8 w-8 rounded-lg bg-amber-500/10 dark:bg-amber-500/20 text-amber-500 flex items-center justify-center shrink-0">
                    <Flame className="h-4 w-4 stroke-[2.2]" />
                  </div>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                      Login Streak & Milestone Rewards
                    </h3>
                    <p className="text-xs text-slate-500 dark:text-slate-400">
                      Earn permanent Rank Titles and Avatar Rings by logging in on consecutive days.
                    </p>
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => setStreakModalOpen(true)}
                  className="h-8 px-3 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50/80 hover:bg-slate-100 dark:bg-slate-800 dark:hover:bg-slate-700 text-xs font-semibold text-slate-700 dark:text-slate-200 inline-flex items-center gap-1.5 transition-all duration-150 cursor-pointer active:scale-[0.97] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A77FF] self-start sm:self-auto shrink-0"
                >
                  <Trophy className="h-3.5 w-3.5 text-amber-500 stroke-[2]" />
                  <span>Open Daily Check-in</span>
                </button>
              </div>

              {/* Streak KPIs (3 Single-Source Telemetry Boxes) */}
              <div className="grid grid-cols-3 gap-3">
                <div className="rounded-xl border border-slate-200/70 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/60 p-3.5">
                  <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                    Current Streak
                  </p>
                  <p className="mt-1 text-xl font-bold font-mono text-slate-900 dark:text-white tabular-nums">
                    {currentStreak}d
                  </p>
                </div>

                <div className="rounded-xl border border-slate-200/70 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/60 p-3.5">
                  <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                    Longest Streak
                  </p>
                  <p className="mt-1 text-xl font-bold font-mono text-slate-900 dark:text-white tabular-nums">
                    {longestStreak}d
                  </p>
                </div>

                <div className="rounded-xl border border-slate-200/70 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950/60 p-3.5">
                  <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400">
                    Total Active Days
                  </p>
                  <p className="mt-1 text-xl font-bold font-mono text-slate-900 dark:text-white tabular-nums">
                    {totalCheckinDays}d
                  </p>
                </div>
              </div>

              {/* Progress toward Next Milestone */}
              <div className="space-y-2">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-medium text-slate-600 dark:text-slate-300">
                    {nextTier
                      ? `Next reward: ${nextTier.title} (${nextTier.ringName})`
                      : "All 4 Milestone Rewards Unlocked"}
                  </span>
                  <span className="font-mono font-semibold text-slate-700 dark:text-slate-200 tabular-nums">
                    {Math.min(longestStreak, milestoneTarget)}/{milestoneTarget}d
                  </span>
                </div>
                <div className="h-2 w-full rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                  <div
                    style={{ width: `${milestoneProgressPercent}%` }}
                    className="h-full bg-[#0A77FF] transition-all duration-300 ease-out"
                  />
                </div>
              </div>

              {streakRewardError && (
                <div className="rounded-lg border border-rose-200 dark:border-rose-900/60 bg-rose-50/80 dark:bg-rose-950/40 px-3 py-2 text-xs text-rose-600 dark:text-rose-400 flex items-start gap-2">
                  <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                  <span>{streakRewardError}</span>
                </div>
              )}

              {/* 4 Unlockable Milestone Tiers Grid */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {STREAK_MILESTONES.map((tier) => {
                  const isUnlocked = longestStreak >= tier.days
                  const isEquipped = activeTier?.days === tier.days
                  const isSubmitting = equippingDays === tier.days
                  const TierIcon = tier.icon

                  return (
                    <div
                      key={tier.days}
                      className={`rounded-xl border p-3.5 flex items-center justify-between gap-3 transition-colors duration-150 ${
                        isEquipped
                          ? "border-[#0A77FF]/45 bg-[#0A77FF]/[0.04] dark:bg-[#0A77FF]/[0.08]"
                          : isUnlocked
                          ? "border-slate-200/90 dark:border-slate-800 bg-white dark:bg-slate-900"
                          : "border-slate-200/60 dark:border-slate-800/60 bg-slate-50/60 dark:bg-slate-950/40 opacity-85"
                      }`}
                    >
                      <div className="flex items-center gap-3 min-w-0">
                        <div
                          className={`h-10 w-10 rounded-full bg-[#0A77FF] text-white flex items-center justify-center font-bold text-xs shrink-0 overflow-hidden ${
                            isUnlocked
                              ? tier.previewRingClass
                              : "ring-2 ring-slate-200 dark:ring-slate-800 grayscale opacity-70"
                          }`}
                        >
                          {resolvedAvatarUrl ? (
                            <img
                              src={resolvedAvatarUrl}
                              alt={tier.title}
                              className="h-full w-full object-cover"
                            />
                          ) : (
                            <span>{displayName.charAt(0).toUpperCase()}</span>
                          )}
                        </div>

                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <TierIcon
                              className={`h-3.5 w-3.5 shrink-0 ${
                                isUnlocked ? tier.accentTextClass : "text-slate-400"
                              }`}
                            />
                            <p className="text-xs font-bold text-slate-900 dark:text-white truncate">
                              {tier.title}
                            </p>
                          </div>
                          <p className="text-[11px] text-slate-500 dark:text-slate-400 truncate mt-0.5">
                            {tier.ringName} ·{" "}
                            <span className="font-mono tabular-nums">{tier.days}d</span>
                          </p>
                        </div>
                      </div>

                      <div className="shrink-0">
                        {isEquipped ? (
                          <span className="inline-flex items-center gap-1 rounded-lg bg-[#0A77FF]/10 dark:bg-[#0A77FF]/20 px-2.5 py-1.5 text-[11px] font-semibold text-[#0A77FF] dark:text-sky-300">
                            <Check className="h-3 w-3 stroke-[2.4]" />
                            <span>Equipped</span>
                          </span>
                        ) : isUnlocked ? (
                          <button
                            type="button"
                            disabled={equippingDays !== null}
                            onClick={() => void handleEquipMilestone(tier.days)}
                            className="h-7 px-2.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 text-[11px] font-semibold text-slate-800 dark:text-slate-200 inline-flex items-center gap-1 transition-all duration-150 cursor-pointer active:scale-[0.97] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A77FF] disabled:opacity-50"
                          >
                            {isSubmitting ? (
                              <Loader2 className="h-3 w-3 animate-spin" />
                            ) : (
                              <span>Equip</span>
                            )}
                          </button>
                        ) : (
                          <span className="inline-flex items-center gap-1 rounded-lg bg-slate-100 dark:bg-slate-800 px-2 py-1 text-[11px] font-mono font-medium text-slate-500 dark:text-slate-400 tabular-nums">
                            <Lock className="h-3 w-3" />
                            <span>
                              {longestStreak}/{tier.days}d
                            </span>
                          </span>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            </div>

            {/* 4. Personal Information Form */}
            <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-6 shadow-2xs space-y-5">
              <div>
                <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                  Personal Information
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                  Update your display name across roadmaps, quizzes, and AI tutor sessions.
                </p>
              </div>

              <form onSubmit={handleUpdateProfile} className="space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  {/* Full Name Input */}
                  <div className="space-y-1.5">
                    <label
                      htmlFor="profile-fullname"
                      className="block text-xs font-medium text-slate-700 dark:text-slate-300"
                    >
                      Full Name
                    </label>
                    <input
                      id="profile-fullname"
                      type="text"
                      maxLength={100}
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      placeholder="e.g. John Doe"
                      className="w-full h-9 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950 px-3 text-xs text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A77FF]"
                    />
                  </div>

                  {/* Email Read-only */}
                  <div className="space-y-1.5">
                    <label
                      htmlFor="profile-email"
                      className="block text-xs font-medium text-slate-700 dark:text-slate-300"
                    >
                      Email Address
                    </label>
                    <div className="relative">
                      <input
                        id="profile-email"
                        type="email"
                        disabled
                        value={profile?.email || ""}
                        className="w-full h-9 rounded-lg border border-slate-200/60 dark:border-slate-800/60 bg-slate-100/70 dark:bg-slate-900/60 px-3 text-xs text-slate-500 dark:text-slate-400 cursor-not-allowed select-none pr-20"
                      />
                      <span className="absolute right-2.5 top-2 inline-flex items-center gap-1 rounded bg-emerald-500/10 dark:bg-emerald-500/20 px-1.5 py-0.5 text-[10px] font-medium text-emerald-600 dark:text-emerald-400">
                        <ShieldCheck className="h-3 w-3" />
                        <span>Verified</span>
                      </span>
                    </div>
                  </div>
                </div>

                {profileErrorMsg && (
                  <div className="rounded-lg border border-rose-200 dark:border-rose-900/60 bg-rose-50/80 dark:bg-rose-950/40 px-3 py-2 text-xs text-rose-600 dark:text-rose-400 flex items-start gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                    <span>{profileErrorMsg}</span>
                  </div>
                )}

                {profileSuccessMsg && (
                  <div className="rounded-lg border border-emerald-200 dark:border-emerald-900/60 bg-emerald-50/80 dark:bg-emerald-950/40 px-3 py-2 text-xs text-emerald-600 dark:text-emerald-400 flex items-center gap-2">
                    <Check className="h-4 w-4 shrink-0" />
                    <span>{profileSuccessMsg}</span>
                  </div>
                )}

                <div className="flex justify-end pt-1">
                  <button
                    type="submit"
                    disabled={isSavingProfile}
                    className="h-9 px-4 rounded-xl bg-[#0A77FF] hover:bg-[#0866DF] disabled:opacity-50 text-white text-xs font-semibold inline-flex items-center gap-1.5 transition-all cursor-pointer active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A77FF]"
                  >
                    {isSavingProfile ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        <span>Saving...</span>
                      </>
                    ) : (
                      <>
                        <Check className="h-3.5 w-3.5 stroke-[2.2]" />
                        <span>Save Changes</span>
                      </>
                    )}
                  </button>
                </div>
              </form>
            </div>

            {/* 5. Security & Password Form */}
            <div className="rounded-2xl border border-slate-200/80 dark:border-slate-800/80 bg-white dark:bg-slate-900 p-6 shadow-2xs space-y-5">
              <div>
                <div className="flex items-center gap-2">
                  <Lock className="h-4 w-4 text-slate-700 dark:text-slate-300 stroke-[1.8]" />
                  <h3 className="text-sm font-semibold text-slate-900 dark:text-white">
                    Security & Password
                  </h3>
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                  Ensure your account is protected with a secure password of at least 8 characters.
                </p>
              </div>

              <form onSubmit={handleChangePassword} className="space-y-4">
                {/* Current Password */}
                <div className="space-y-1.5">
                  <label
                    htmlFor="current-password"
                    className="block text-xs font-medium text-slate-700 dark:text-slate-300"
                  >
                    Current Password
                  </label>
                  <div className="relative">
                    <input
                      id="current-password"
                      type={showCurrentPass ? "text" : "password"}
                      required
                      value={currentPassword}
                      onChange={(e) => setCurrentPassword(e.target.value)}
                      placeholder="Enter your current password"
                      className="w-full h-9 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950 px-3 pr-10 text-xs text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A77FF]"
                    />
                    <button
                      type="button"
                      onClick={() => setShowCurrentPass((prev) => !prev)}
                      aria-label={showCurrentPass ? "Hide current password" : "Show current password"}
                      className="absolute right-2.5 top-2.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 transition-colors cursor-pointer"
                    >
                      {showCurrentPass ? (
                        <EyeOff className="h-4 w-4 stroke-[1.75]" />
                      ) : (
                        <Eye className="h-4 w-4 stroke-[1.75]" />
                      )}
                    </button>
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  {/* New Password */}
                  <div className="space-y-1.5">
                    <label
                      htmlFor="new-password"
                      className="block text-xs font-medium text-slate-700 dark:text-slate-300"
                    >
                      New Password
                    </label>
                    <div className="relative">
                      <input
                        id="new-password"
                        type={showNewPass ? "text" : "password"}
                        required
                        minLength={8}
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                        placeholder="At least 8 characters"
                        className="w-full h-9 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950 px-3 pr-10 text-xs text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A77FF]"
                      />
                      <button
                        type="button"
                        onClick={() => setShowNewPass((prev) => !prev)}
                        aria-label={showNewPass ? "Hide new password" : "Show new password"}
                        className="absolute right-2.5 top-2.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 transition-colors cursor-pointer"
                      >
                        {showNewPass ? (
                          <EyeOff className="h-4 w-4 stroke-[1.75]" />
                        ) : (
                          <Eye className="h-4 w-4 stroke-[1.75]" />
                        )}
                      </button>
                    </div>
                  </div>

                  {/* Confirm Password */}
                  <div className="space-y-1.5">
                    <label
                      htmlFor="confirm-password"
                      className="block text-xs font-medium text-slate-700 dark:text-slate-300"
                    >
                      Confirm New Password
                    </label>
                    <div className="relative">
                      <input
                        id="confirm-password"
                        type={showConfirmPass ? "text" : "password"}
                        required
                        minLength={8}
                        value={confirmPassword}
                        onChange={(e) => setConfirmPassword(e.target.value)}
                        placeholder="Re-enter new password"
                        className="w-full h-9 rounded-lg border border-slate-200 dark:border-slate-800 bg-slate-50/70 dark:bg-slate-950 px-3 pr-10 text-xs text-slate-900 dark:text-slate-100 placeholder:text-slate-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0A77FF]"
                      />
                      <button
                        type="button"
                        onClick={() => setShowConfirmPass((prev) => !prev)}
                        aria-label={showConfirmPass ? "Hide confirm password" : "Show confirm password"}
                        className="absolute right-2.5 top-2.5 text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 transition-colors cursor-pointer"
                      >
                        {showConfirmPass ? (
                          <EyeOff className="h-4 w-4 stroke-[1.75]" />
                        ) : (
                          <Eye className="h-4 w-4 stroke-[1.75]" />
                        )}
                      </button>
                    </div>
                  </div>
                </div>

                {passwordErrorMsg && (
                  <div className="rounded-lg border border-rose-200 dark:border-rose-900/60 bg-rose-50/80 dark:bg-rose-950/40 px-3 py-2 text-xs text-rose-600 dark:text-rose-400 flex items-start gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
                    <span>{passwordErrorMsg}</span>
                  </div>
                )}

                {passwordSuccessMsg && (
                  <div className="rounded-lg border border-emerald-200 dark:border-emerald-900/60 bg-emerald-50/80 dark:bg-emerald-950/40 px-3 py-2 text-xs text-emerald-600 dark:text-emerald-400 flex items-center gap-2">
                    <Check className="h-4 w-4 shrink-0" />
                    <span>{passwordSuccessMsg}</span>
                  </div>
                )}

                <div className="flex justify-end pt-1">
                  <button
                    type="submit"
                    disabled={isChangingPass || !currentPassword || !newPassword || !confirmPassword}
                    className="h-9 px-4 rounded-xl bg-slate-900 hover:bg-slate-800 dark:bg-white dark:hover:bg-slate-100 dark:text-slate-900 text-white disabled:opacity-50 text-xs font-semibold inline-flex items-center gap-1.5 transition-all cursor-pointer active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-slate-400"
                  >
                    {isChangingPass ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        <span>Updating Password...</span>
                      </>
                    ) : (
                      <>
                        <Lock className="h-3.5 w-3.5 stroke-[2]" />
                        <span>Update Password</span>
                      </>
                    )}
                  </button>
                </div>
              </form>
            </div>
          </div>
        </div>
      </div>

      <DailyStreakModal
        isOpen={streakModalOpen}
        onClose={() => setStreakModalOpen(false)}
        user={profile}
        onUserUpdated={(updated) => setProfile(updated)}
      />
    </div>
  )
}
