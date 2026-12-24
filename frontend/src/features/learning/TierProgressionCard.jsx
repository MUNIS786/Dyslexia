/**
 * frontend/src/features/learning/TierProgressionCard.jsx — ZPD Progression Card.
 * Displays current difficulty tier (1-5), streak, tasks completed today, and ZPD zone details.
 */
import React from 'react'
import { Card, Badge } from '../../components/ui'

const TIERS = [
  { level: 1, name: 'Foundation', icon: '🌱' },
  { level: 2, name: 'Developing', icon: '🌿' },
  { level: 3, name: 'Progressing', icon: '🌳' },
  { level: 4, name: 'Independent', icon: '🚀' },
  { level: 5, name: 'Advanced', icon: '⭐' },
]

export default function TierProgressionCard({
  learningState,
  tierCalibration,
}) {
  const currentTier =
    learningState?.activeDifficultyTier ||
    learningState?.active_difficulty_tier ||
    1
  const streak =
    learningState?.currentStreak || learningState?.current_streak || 0
  const tasksCompleted =
    learningState?.todayTasksCompleted ||
    learningState?.today_tasks_completed ||
    0
  const tasksAssigned =
    learningState?.todayTasksAssigned ||
    learningState?.today_tasks_assigned ||
    4

  const activeTierMeta =
    TIERS.find((t) => t.level === currentTier) || TIERS[0]

  return (
    <Card className="mb-6 bg-white border border-slate-200 shadow-card">
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
        {/* Tier Info & Badge */}
        <div className="min-w-0">
          <div className="flex items-start sm:items-center gap-3 mb-1.5">
            <span className="text-3xl shrink-0" role="img" aria-label="tier icon">
              {activeTierMeta.icon}
            </span>
            <div className="min-w-0">
              <p className="font-sans text-[11px] text-slate-500 uppercase tracking-wider font-bold">
                Your Learning Level (ZPD)
              </p>
              <h2 className="dyslexia-text font-bold text-lg sm:text-xl text-slate-900 leading-snug">
                Level {currentTier} — {activeTierMeta.name}
              </h2>
            </div>
          </div>
          <p className="dyslexia-text text-sm text-slate-600 mt-1 max-w-xl leading-relaxed">
            {tierCalibration?.description ||
              'Content pacing is calibrated to provide optimal challenge without frustration.'}
          </p>
        </div>

        {/* Quick Stats: Streak & Tasks */}
        <div className="flex flex-wrap sm:flex-nowrap items-stretch gap-3 shrink-0 font-sans">
          <div className="flex-1 sm:flex-none min-w-[104px] bg-amber-50/70 rounded-2xl px-4 py-2.5 border border-amber-200 text-center">
            <p className="text-lg sm:text-xl font-bold text-slate-900 leading-tight whitespace-nowrap">
              <span aria-hidden="true">🔥</span> {streak}
            </p>
            <p className="text-[11px] text-amber-900 font-semibold mt-0.5">
              Day Streak
            </p>
          </div>
          <div className="flex-1 sm:flex-none min-w-[104px] bg-indigo-50/70 rounded-2xl px-4 py-2.5 border border-indigo-200 text-center">
            <p className="text-lg sm:text-xl font-bold text-indigo-700 leading-tight whitespace-nowrap">
              {tasksCompleted}/{tasksAssigned}
            </p>
            <p className="text-[11px] text-indigo-900 font-semibold mt-0.5">
              Today&apos;s Tasks
            </p>
          </div>
        </div>
      </div>

      {/* 5-Step Visual Progression Track */}
      <div className="mt-5 pt-4 border-t border-slate-100 font-sans">
        <p className="text-xs text-slate-500 mb-2.5 font-semibold">
          Progress Track
        </p>
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-2 sm:gap-2.5">
          {TIERS.map((t) => {
            const isCurrent = t.level === currentTier
            const isPast = t.level < currentTier

            return (
              <div
                key={t.level}
                className={`p-2.5 sm:p-3 rounded-xl text-center border transition-all min-w-0 ${
                  isCurrent
                    ? 'bg-indigo-600 text-white font-bold border-indigo-600 shadow-sm ring-2 ring-amber-400 ring-offset-1'
                    : isPast
                    ? 'bg-emerald-50 border-emerald-200 text-emerald-800'
                    : 'bg-slate-50 border-slate-200 text-slate-500'
                }`}
              >
                <p className="text-base mb-0.5" aria-hidden="true">{t.icon}</p>
                <p className="text-xs font-bold leading-snug">
                  Lvl {t.level}
                </p>
                <p className={`text-[11px] leading-snug mt-0.5 ${isCurrent ? 'text-indigo-100' : ''}`}>
                  {t.name}
                </p>
              </div>
            )
          })}
        </div>
      </div>
    </Card>
  )
}
