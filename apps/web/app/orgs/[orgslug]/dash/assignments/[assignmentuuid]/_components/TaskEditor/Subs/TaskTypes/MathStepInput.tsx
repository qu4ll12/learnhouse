'use client'
import { mathliveToMaxima } from '@/lib/assignments/mathSteps'
import type { MathfieldElement } from 'mathlive'
import React, { useEffect, useRef, useState } from 'react'

type MathStepInputProps = {
  value: string
  onChange: (_maxima: string) => void
  onEnter: () => void
  readOnly: boolean
  ariaLabel: string
  fallback: React.ReactNode
}

// A MathLive field for one STACK step; it reports Maxima strings. MathLive
// touches `window`, so it is imported in an effect; `fallback` shows until it
// loads and stays if it fails to load.
export default function MathStepInput({ value, onChange, onEnter, readOnly, ariaLabel, fallback }: MathStepInputProps) {
  const hostRef = useRef<HTMLDivElement>(null)
  const fieldRef = useRef<MathfieldElement | null>(null)
  const [ready, setReady] = useState(false)
  // The value the field holds, so only outside changes (clear, take back) are written into it.
  const shown = useRef('')
  const handlers = useRef({ onChange, onEnter })
  useEffect(() => { handlers.current = { onChange, onEnter } })

  useEffect(() => {
    let cancelled = false
    let mf: MathfieldElement | null = null
    const onInput = () => {
      shown.current = mathliveToMaxima(mf!.getValue('ascii-math'))
      handlers.current.onChange(shown.current)
    }
    // Only Enter adds a step: MathLive's `change` also fires on blur.
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Enter') return
      e.preventDefault()
      handlers.current.onEnter()
    }
    ;(async () => {
      try {
        const { MathfieldElement } = await import('mathlive')
        await import('mathlive/fonts.css')
        if (cancelled || !hostRef.current) return
        MathfieldElement.soundsDirectory = null
        MathfieldElement.fontsDirectory = null
        mf = new MathfieldElement()
        // Otherwise x^10 becomes x^1 0.
        mf.smartSuperscript = false
        mf.className = 'w-full'
        mf.addEventListener('input', onInput)
        mf.addEventListener('keydown', onKeyDown)
        hostRef.current.appendChild(mf)
        // Setting shortcuts before the field is mounted throws.
        mf.inlineShortcuts = { ...mf.inlineShortcuts, abs: '\\left|#?\\right|' }
        fieldRef.current = mf
        setReady(true)
      } catch {
        // Keep the fallback.
      }
    })()
    return () => {
      cancelled = true
      mf?.removeEventListener('input', onInput)
      mf?.removeEventListener('keydown', onKeyDown)
      mf?.remove()
    }
  }, [])

  useEffect(() => {
    const field = fieldRef.current
    if (!ready || !field) return
    field.readOnly = readOnly
    field.setAttribute('aria-label', ariaLabel)
    if (value !== shown.current) {
      shown.current = value
      field.setValue(value, { format: 'ascii-math' })
    }
  }, [ready, value, readOnly, ariaLabel])

  return (
    <>
      {!ready && fallback}
      <div
        ref={hostRef}
        hidden={!ready}
        className="rounded-xl border border-neutral-200 bg-white px-3 py-2 text-lg focus-within:border-teal-500 focus-within:ring-4 focus-within:ring-teal-500/15"
      />
    </>
  )
}
