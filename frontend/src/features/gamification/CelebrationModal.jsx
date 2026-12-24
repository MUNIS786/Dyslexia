/**
 * frontend/src/features/gamification/CelebrationModal.jsx
 *
 * Calm, encouraging celebration popup when a learner earns new badges or milestones.
 * Strictly avoids sensory overload: no flashing lights, no audio autoplay,
 * respects prefers-reduced-motion preferences.
 */
import React from 'react'
import { Button, Modal } from '../../components/ui'

export default function CelebrationModal({
  isOpen,
  onClose,
  pointsAwarded = 0,
  newBadges = [],
  celebrationMessage,
}) {
  if (!isOpen) return null

  const heading = newBadges.length > 0 ? 'New Badge Unlocked!' : 'Awesome Practice!'

  return (
    <Modal open={isOpen} onClose={onClose} title={heading} size="sm">
      <div id="celebration-modal-overlay" className="text-center space-y-5">
        {/* Celebration Icon */}
        <div
          className="w-20 h-20 mx-auto bg-amber-50 rounded-2xl flex items-center justify-center text-4xl border border-amber-200"
          aria-hidden="true"
        >
          {newBadges.length > 0 ? '🏆' : '🌟'}
        </div>

        <p className="dyslexia-text text-sm sm:text-base text-slate-600 font-medium leading-relaxed">
          {celebrationMessage || `You earned ${pointsAwarded} learning points! Keep up the wonderful work.`}
        </p>

        {/* Display New Badges if any */}
        {newBadges && newBadges.length > 0 && (
          <div className="space-y-3">
            {newBadges.map((badge) => (
              <div
                key={badge.badgeId}
                className="bg-amber-50/80 rounded-2xl p-4 border border-amber-200 flex items-center gap-3 text-left"
              >
                <span className="text-3xl shrink-0" aria-hidden="true">
                  {badge.icon}
                </span>
                <div className="min-w-0">
                  <h4 className="font-sans text-sm font-bold text-amber-950">
                    {badge.title}
                  </h4>
                  <p className="font-sans text-xs text-amber-900/80 font-medium mt-0.5">
                    {badge.description}
                  </p>
                </div>
              </div>
            ))}
          </div>
        )}

        <Button
          id="btn-close-celebration"
          variant="primary"
          size="lg"
          onClick={onClose}
          className="w-full"
        >
          Continue Learning
        </Button>
      </div>
    </Modal>
  )
}
