/**
 * frontend/src/features/learning/InteractiveTaskPlayer.jsx — Accessible Interactive Micro-Task Player.
 * Supports phoneme blending, rapid naming, sight word building, comprehension, and reversal discrimination.
 * Tracks latency, hesitations, and hints, with Web Speech API read-aloud support.
 */
import React, { useState, useEffect, useRef } from 'react'
import { Card, Button, Badge } from '../../components/ui'

export default function InteractiveTaskPlayer({
  activity,
  onClose,
  onSubmitAttempt,
  submitting = false,
}) {
  const payload = activity?.contentPayload || {}
  const [selectedOption, setSelectedOption] = useState(null)
  const [isAnswered, setIsAnswered] = useState(false)
  const [isCorrect, setIsCorrect] = useState(false)
  const [showHint, setShowHint] = useState(false)
  const [hintsUsed, setHintsUsed] = useState(0)
  const [hesitations, setHesitations] = useState(0)
  const [secondsElapsed, setSecondsElapsed] = useState(0)
  const [isFinished, setIsFinished] = useState(false)
  const [scorePercent, setScorePercent] = useState(0)

  // Timer & Hesitation Tracking
  const lastInteractionRef = useRef(Date.now())
  const timerRef = useRef(null)

  useEffect(() => {
    lastInteractionRef.current = Date.now()
    timerRef.current = setInterval(() => {
      setSecondsElapsed((prev) => prev + 1)

      // Hesitation detection: if no interaction for > 8 seconds, count as hesitation
      const idle = (Date.now() - lastInteractionRef.current) / 1000
      if (idle >= 8.0 && !isAnswered) {
        setHesitations((h) => h + 1)
        lastInteractionRef.current = Date.now() // reset window
      }
    }, 1000)

    return () => {
      if (timerRef.current) clearInterval(timerRef.current)
    }
  }, [isAnswered])

  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && !submitting) {
        onClose()
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [onClose, submitting])

  // Reset interaction timer on clicks
  const registerInteraction = () => {
    lastInteractionRef.current = Date.now()
  }

  // Audio TTS helper
  const speakText = (text) => {
    registerInteraction()
    if (!window.speechSynthesis) return
    window.speechSynthesis.cancel()
    const utterance = new SpeechSynthesisUtterance(text)
    utterance.rate = 0.85
    utterance.lang = 'en-US'
    window.speechSynthesis.speak(utterance)
  }

  const handleRequestHint = () => {
    registerInteraction()
    if (!showHint) {
      setShowHint(true)
      setHintsUsed((h) => h + 1)
    }
  }

  const handleSelectOption = (opt) => {
    if (isAnswered) return
    registerInteraction()
    setSelectedOption(opt.id)
    setIsAnswered(true)

    const correct = Boolean(opt.isCorrect)
    setIsCorrect(correct)

    // Calculate score: 100 base, -15 if hint used
    let score = correct ? 100.0 : 40.0
    if (showHint && correct) {
      score = Math.max(70.0, score - 15.0)
    }
    setScorePercent(score)
    setIsFinished(true)

    if (correct) {
      speakText('Correct! ' + (payload.explanation || 'Great job!'))
    } else {
      speakText('Keep trying! ' + (payload.hint || 'Take a close look!'))
    }
  }

  const handleCompleteSpeedNaming = () => {
    registerInteraction()
    setIsAnswered(true)
    setIsCorrect(true)
    const score = hesitations > 2 ? 80.0 : 100.0
    setScorePercent(score)
    setIsFinished(true)
  }

  const handleFinalSubmit = () => {
    if (onSubmitAttempt) {
      onSubmitAttempt({
        activityId: activity.id,
        scorePercent: scorePercent,
        durationSeconds: Math.max(1, secondsElapsed),
        hesitationCount: hesitations,
        hintsRequested: hintsUsed,
        completed: true,
      })
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="task-player-title"
      className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4"
    >
      <Card className="max-w-2xl w-full max-h-[90vh] max-w-[calc(100vw-2rem)] overflow-y-auto flex flex-col justify-between border border-slate-200 shadow-2xl animate-fade-in">
        {/* Top Header */}
        <div className="flex items-center justify-between border-b border-slate-200 pb-3 mb-4">
          <div className="flex items-center gap-2">
            <span className="text-2xl" aria-hidden="true">🎯</span>
            <div>
              <h2 id="task-player-title" className="dyslexia-text font-bold text-lg text-slate-900">
                {activity.title}
              </h2>
              <p className="dyslexia-text text-xs text-slate-500">
                Level {activity.difficultyTier} • {activity.domain?.replace('_', ' ')}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Badge color="indigo">⏱ {secondsElapsed}s</Badge>
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="text-slate-400 hover:text-slate-600 text-xl font-bold px-2 py-1 rounded focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600"
              aria-label="Close task"
            >
              ✕
            </button>
          </div>
        </div>

        {/* Challenge Body */}
        <div className="flex-1 my-2">
          {/* Audio Prompt button & Instruction */}
          <div className="bg-indigo-50/60 border border-indigo-200 rounded-2xl p-4 mb-4 flex items-start gap-3">
            <button
              type="button"
              onClick={() => speakText(payload.audioPrompt || payload.instruction || activity.title)}
              className="w-12 h-12 bg-indigo-600 hover:bg-indigo-700 text-white rounded-xl flex items-center justify-center text-xl shadow flex-shrink-0 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-600"
              title="Listen to instruction"
              aria-label="Listen out loud"
            >
              🔊
            </button>
            <div className="flex-1">
              <p className="dyslexia-text text-sm font-semibold text-slate-800">
                {payload.instruction || 'Follow the instructions below:'}
              </p>
              {payload.passage && (
                <div className="mt-3 p-3 bg-white rounded-xl border border-slate-200 text-base leading-relaxed text-slate-800 dyslexia-text">
                  {payload.passage}
                </div>
              )}
              {payload.question && (
                <p className="dyslexia-text text-base font-bold text-indigo-900 mt-3">
                  {payload.question}
                </p>
              )}
            </div>
          </div>

          {/* Speed Naming Grid (special interactive payload) */}
          {payload.type === 'speed_naming' && payload.items && (
            <div className="mb-4">
              <p className="dyslexia-text text-xs text-slate-500 mb-2 text-center">
                Read through each item from left to right as fast as you can:
              </p>
              <div className="grid grid-cols-3 sm:grid-cols-6 gap-3 mb-4">
                {payload.items.map((item, idx) => (
                  <div
                    key={item.id || idx}
                    className="p-4 rounded-xl flex flex-col items-center justify-center border-2 border-slate-200 font-bold text-lg shadow-sm"
                    style={{ backgroundColor: item.color || '#FFF' }}
                  >
                    <span className="text-slate-900">{item.label}</span>
                  </div>
                ))}
              </div>
              {!isFinished && (
                <Button
                  onClick={handleCompleteSpeedNaming}
                  className="w-full py-3 text-lg"
                  size="lg"
                >
                  ✓ I finished naming them!
                </Button>
              )}
            </div>
          )}

          {/* Standard Multiple Choice / Phoneme / Visual Options */}
          {payload.options && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mb-4">
              {payload.options.map((opt) => {
                const isThisSelected = selectedOption === opt.id
                let btnStyle = 'bg-white hover:bg-slate-50 border-slate-200'

                if (isAnswered) {
                  if (opt.isCorrect) {
                    btnStyle = 'bg-emerald-100 border-emerald-500 text-emerald-900 font-bold'
                  } else if (isThisSelected && !opt.isCorrect) {
                    btnStyle = 'bg-rose-100 border-rose-500 text-rose-900'
                  } else {
                    btnStyle = 'opacity-40 border-slate-200'
                  }
                }

                return (
                  <button
                    key={opt.id}
                    onClick={() => handleSelectOption(opt)}
                    disabled={isAnswered}
                    className={`p-4 rounded-2xl border-2 text-left transition-all flex items-center gap-3 dyslexia-text text-base ${btnStyle}`}
                  >
                    {opt.icon && <span className="text-3xl">{opt.icon}</span>}
                    {opt.shape && <span className="text-3xl">{opt.shape}</span>}
                    <span className="font-semibold text-lg flex-1">
                      {opt.text || opt.label}
                    </span>
                    {isAnswered && opt.isCorrect && (
                      <span className="text-emerald-600 text-xl font-bold">✓</span>
                    )}
                  </button>
                )
              })}
            </div>
          )}

          {/* Hint Area */}
          {payload.hint && (
            <div className="mb-3">
              {!showHint ? (
                <button
                  type="button"
                  onClick={handleRequestHint}
                  className="text-xs text-indigo-600 hover:text-indigo-800 hover:underline font-semibold flex items-center gap-1 focus:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 rounded px-1"
                >
                  💡 Need a hint?
                </button>
              ) : (
                <div className="bg-amber-50 border border-amber-200 rounded-xl p-3 text-xs text-amber-900 dyslexia-text">
                  <strong>Hint:</strong> {payload.hint}
                </div>
              )}
            </div>
          )}

          {/* Feedback & Explanation */}
          {isAnswered && (
            <div
              className={`p-4 rounded-2xl border mb-3 animate-fade-in ${
                isCorrect ? 'bg-emerald-50 border-emerald-300' : 'bg-amber-50 border-amber-300'
              }`}
            >
              <div className="flex items-center gap-2 mb-1">
                <span className="text-2xl">{isCorrect ? '🎉' : '🌱'}</span>
                <p className="dyslexia-text font-bold text-base">
                  {isCorrect ? 'Awesome job!' : 'Good try!'}
                </p>
              </div>
              <p className="dyslexia-text text-sm text-slate-700">
                {payload.explanation || 'You completed this micro-challenge!'}
              </p>
            </div>
          )}
        </div>

        {/* Footer actions */}
        <div className="border-t border-slate-200 pt-3 flex items-center justify-between gap-2">
          <Button variant="ghost" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>

          {isFinished && (
            <Button
              onClick={handleFinalSubmit}
              disabled={submitting}
              className="px-6 py-2 bg-[#E8A020] hover:bg-[#d4901a] text-white font-bold"
            >
              {submitting ? 'Saving...' : 'Finish & Save Progress →'}
            </Button>
          )}
        </div>
      </Card>
    </div>
  )
}
