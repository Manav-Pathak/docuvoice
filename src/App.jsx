import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle, ArrowLeft, Check, ChevronRight, CircleHelp, Download, FileCheck2,
  FileText, Headphones, Mic, Moon, RefreshCw, ShieldCheck,
  Square, Sun, Upload, WifiOff, X,
} from 'lucide-react'
import { LiveVoice } from './liveVoice'
import './App.css'

const API = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000'

function addressCharacterCount(value, comb) {
  const text = comb ? value.replace(/[.\-\u2010-\u2015]/g, '').trim().replace(/\s+/g, ' ') : value.trim()
  return Array.from(text).length
}

async function api(path, options = {}) {
  const response = await fetch(`${API}${path}`, options)
  if (!response.ok) {
    let detail = `Request failed (${response.status})`
    try {
      const body = await response.json()
      detail = body.detail || detail
    } catch {
      // Keep the HTTP fallback message.
    }
    const error = new Error(detail.message || detail)
    error.fieldKey = detail.field_key
    throw error
  }
  const type = response.headers.get('content-type') || ''
  return type.includes('application/json') ? response.json() : response
}

function App() {
  const [session, setSession] = useState(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [page, setPage] = useState(1)
  const [voiceStatus, setVoiceStatus] = useState('off')
  const [voiceError, setVoiceError] = useState('')
  const [voiceTranscript, setVoiceTranscript] = useState({ user: '', assistant: '' })
  const [previewUrl, setPreviewUrl] = useState('')
  const [exportError, setExportError] = useState(null)
  const [dark, setDark] = useState(false)
  const fileInput = useRef(null)
  const formInput = useRef(null)
  const liveVoice = useRef(null)
  const fieldEditBaseline = useRef(new Map())
  const pendingFieldEdits = useRef(new Map())
  const editQueue = useRef(Promise.resolve())

  useEffect(() => {
    async function bootstrap() {
      try {
        const sessionData = await api('/api/sessions', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode: 'offline' }),
        })
        setSession(sessionData)
      } catch (err) {
        setError(`Could not reach the local DocuVoice backend. ${err.message}`)
      }
    }
    bootstrap()
  }, [])

  useEffect(() => () => liveVoice.current?.stop(), [])
  useEffect(() => {
    if (!previewUrl) return
    const onKey = (event) => { if (event.key === 'Escape') setPreviewUrl('') }
    window.addEventListener('keydown', onKey)
    return () => { URL.revokeObjectURL(previewUrl); window.removeEventListener('keydown', onKey) }
  }, [previewUrl])

  const schema = session?.form_schema || null
  const patientField = schema?.fields.find((field) => field.semantic_key === 'patient_full_name')
  const patientValue = patientField && session?.form?.fields[patientField.key]
  const patientChoices = patientValue?.options || []
  const requiredCount = schema?.fields.filter((field) => field.required).length || 0
  const completedRequired = schema?.fields.filter(
    (field) => field.required && session?.form?.fields[field.key]?.value?.trim(),
  ).length || 0
  const completion = requiredCount ? Math.round((completedRequired / requiredCount) * 100) : 0

  function begin(action) {
    setBusy(action)
    setError('')
    setNotice('')
  }

  function goToPage(nextPage) {
    liveVoice.current?.stop()
    setPage(nextPage)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }

  function focusField(key) {
    window.setTimeout(() => {
      const input = document.getElementById(`field-${key}`)
      input?.scrollIntoView({ behavior: 'smooth', block: 'center' })
      input?.focus({ preventScroll: true })
    }, 50)
  }

  function applySession(updated) {
    setSession((current) => {
      if (!current?.form || !updated.form || current.form.schema_id !== updated.form.schema_id) return updated
      const fields = { ...updated.form.fields }
      for (const key of new Set([...fieldEditBaseline.current.keys(), ...pendingFieldEdits.current.keys()])) {
        if (fields[key] && current.form.fields[key]) {
          fields[key] = { ...fields[key], value: pendingFieldEdits.current.get(key) ?? current.form.fields[key].value }
        }
      }
      return { ...updated, form: { ...updated.form, fields } }
    })
  }

  async function uploadFiles(files) {
    if (!session || !files?.length) return
    begin('upload')
    try {
      let current = session
      for (const file of files) {
        const body = new FormData()
        body.append('file', file)
        current = await api(`/api/sessions/${session.id}/documents`, { method: 'POST', body })
        setSession(current)
      }
      setSession(current)
      setNotice(`${files.length} document${files.length > 1 ? 's' : ''} processed locally.`)
      goToPage(2)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy('')
    }
  }

  async function loadDemo() {
    if (!session) return
    begin('demo')
    try {
      const updated = await api(`/api/sessions/${session.id}/demo`, { method: 'POST' })
      setSession(updated)
      setNotice('Fabricated identity data loaded. No personal information was used.')
      goToPage(2)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy('')
    }
  }

  async function uploadForm(file) {
    if (!session || !file) return
    begin('form-upload')
    liveVoice.current?.stop()
    try {
      await editQueue.current
      const body = new FormData()
      body.append('file', file)
      const updated = await api(`/api/sessions/${session.id}/form-template`, { method: 'POST', body })
      setSession(updated)
      fieldEditBaseline.current.clear()
      pendingFieldEdits.current.clear()
      setVoiceTranscript({ user: '', assistant: '' })
      setExportError(null)
      setNotice(`${updated.uploaded_form.field_count} AcroForm fields discovered and mapped locally.`)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy('')
    }
  }

  function updateField(fieldKey, value) {
    if (!session) return
    pendingFieldEdits.current.set(fieldKey, value)
    editQueue.current = editQueue.current.catch(() => {}).then(async () => {
      const updated = await api(`/api/sessions/${session.id}/fields/${fieldKey}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value }),
      })
      if (pendingFieldEdits.current.get(fieldKey) === value) pendingFieldEdits.current.delete(fieldKey)
      applySession(updated)
      setExportError(null)
    })
    editQueue.current.catch((err) => {
      if (pendingFieldEdits.current.get(fieldKey) === value) pendingFieldEdits.current.delete(fieldKey)
      setError(err.message)
    })
  }

  async function toggleVoice() {
    if (voiceStatus !== 'off') { liveVoice.current?.stop(); return }
    if (!session?.form) return
    setVoiceError('')
    setVoiceTranscript({ user: '', assistant: '' })
    const voice = new LiveVoice({
      apiUrl: API, sessionId: session.id, onStatus: setVoiceStatus,
      onError: setVoiceError,
      onEvent: (event) => {
        if (event.type === 'state') {
          applySession(event.session)
          if (event.message) setNotice(event.message)
          if (event.field) focusField(event.field)
        } else if (event.type === 'navigate') focusField(event.field)
        else if (event.type === 'preview') {
          openPdf().then((result) => voice.sendPreviewResult(event.request_id, result))
        }
        else if (event.type === 'transcript') {
          setVoiceTranscript((current) => ({ ...current, [event.role]:
            ((current.lastRole === event.role ? current[event.role] : '') + event.text).slice(-1200), lastRole: event.role }))
        }
      },
    })
    liveVoice.current = voice
    await voice.start()
  }

  async function openPdf() {
    if (!session) return { error: 'Select a form before export.' }
    const activeField = document.activeElement
    if (activeField?.id.startsWith('field-') && fieldEditBaseline.current.has(activeField.id.slice(6))) {
      activeField.blur()
    }
    setExportError(null)
    setBusy('export')
    try {
      await editQueue.current
      const response = await api(`/api/sessions/${session.id}/export`, { signal: AbortSignal.timeout(30000) })
      if (!(response instanceof Response) || !response.headers.get('content-type')?.includes('application/pdf')) {
        throw new Error('The export did not return a PDF. Please try again.')
      }
      setPreviewUrl(URL.createObjectURL(await response.blob()))
      return { preview_ready: true }
    } catch (err) {
      const message = err.name === 'TimeoutError' ? 'PDF preview took too long. Please try again.' : err.message
      setExportError({ message, fieldKey: err.fieldKey })
      if (err.fieldKey) focusField(err.fieldKey)
      return { error: message }
    } finally {
      setBusy('')
    }
  }

  const groupedFields = useMemo(() => {
    if (!schema?.fields) return []
    return Object.entries(schema.fields.reduce((groups, field) => {
      groups[field.section] ||= []
      groups[field.section].push(field)
      return groups
    }, {}))
  }, [schema])

  return (
    <div className={dark ? 'app dark' : 'app'}>
      <header className="topbar">
        <a className="brand" href="#top" aria-label="DocuVoice home">
          <span className="brand-mark"><FileText size={19} /></span>
          <span>Docu<span>Voice</span></span>
        </a>
        <div className="header-actions">
          <button className="icon-button" onClick={() => setDark((value) => !value)} aria-label="Toggle theme">{dark ? <Sun size={18} /> : <Moon size={18} />}</button>
          <button className="help-button"><CircleHelp size={17} /> Help</button>
        </div>
      </header>

      <main id="top">
        <section className="hero-section">
          {/* <div className="eyebrow"><Sparkles size={14} /> Private by design · works offline</div> */}
          <h1>{page === 1 ? <>Documents in. <span>Start here.</span></> : <>Your form. <span>Your words.</span></>}</h1>
          <p>{page === 1 ? 'Upload your supporting documents. We’ll extract their details before you choose a form.' : 'Upload a fillable PDF, review the details, and complete it by typing or speaking.'}</p>
          <div className="privacy-line"><ShieldCheck size={17} /> Documents are processed locally</div>
        </section>

        <nav className="page-steps" aria-label="Form filling steps">
          <button aria-current={page === 1 ? 'step' : undefined} onClick={() => goToPage(1)} disabled={!!busy}><span>1</span> Documents {session?.documents.length > 0 && <Check size={15} />}</button>
          <ChevronRight size={17} />
          <button aria-current={page === 2 ? 'step' : undefined} onClick={() => goToPage(2)} disabled={!session?.documents.length || !!busy}><span>2</span> Upload & complete form</button>
        </nav>

        {error && <div className="alert error"><AlertTriangle size={18} /><span>{error}</span><button onClick={() => setError('')}><X size={16} /></button></div>}
        {notice && <div className="alert success"><Check size={18} /><span>{notice}</span><button onClick={() => setNotice('')}><X size={16} /></button></div>}

        <div className="upload-page">
          {page === 1 && (
          <section className="panel upload-panel">
            <div className="panel-heading">
              <div><span className="step-number">1</span><div><h2>Add supporting documents</h2><p>Identity documents, policies, bills, photo and signature</p></div></div>
              <span className="local-badge"><WifiOff size={13} /> Local OCR</span>
            </div>
            <div className="dropzone" aria-disabled={!session || !!busy} onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); if (session && !busy) fileInput.current?.click() } }} onDragOver={(event) => event.preventDefault()} onDrop={(event) => { event.preventDefault(); if (!busy) uploadFiles([...event.dataTransfer.files]) }} onClick={() => { if (session && !busy) fileInput.current?.click() }} role="button" tabIndex="0">
              <input ref={fileInput} type="file" accept=".pdf,.png,.jpg,.jpeg,.webp" multiple hidden onChange={(event) => uploadFiles([...event.target.files])} />
              <span className="upload-icon">{busy === 'upload' ? <RefreshCw className="spin" /> : <Upload />}</span>
              <strong>{busy === 'upload' ? 'Processing locally…' : 'Drop documents here'}</strong>
              <span>or click to browse · PDF, PNG, JPG · max 15 MB</span>
            </div>
            <div className="demo-row"><span>Nothing safe to upload?</span><button onClick={loadDemo} disabled={!session || !!busy}>Use fabricated demo identity <ChevronRight size={15} /></button></div>
            <div className="document-list">
              {session?.documents.map((document) => (
                <article className="document-card" key={document.id}>
                  <span><FileCheck2 size={20} /></span>
                  <div><strong>{document.filename}</strong><small>{document.document_type.replaceAll('_', ' ')} · {Object.keys(document.fields).length} fields found</small></div>
                  <Check size={18} />
                </article>
              ))}
            </div>
            {!!session?.documents.length && <button className="primary-button continue-button" disabled={!!busy} onClick={() => goToPage(2)}>Continue to form <ChevronRight size={17} /></button>}
          </section>
          )}
          {page === 2 && (
          <section className="panel form-choice">
            <div className="panel-heading"><div><span className="step-number">2</span><div><h2>Upload the form</h2><p>AcroForm PDF with fillable fields</p></div></div><span className="local-badge"><FileCheck2 size={13} /> AcroForm</span></div>
            <div
              className={`form-dropzone ${session?.uploaded_form ? 'has-form' : ''}`}
              onDragOver={(event) => event.preventDefault()}
              onDrop={(event) => { event.preventDefault(); if (!busy) uploadForm(event.dataTransfer.files[0]) }}
              onClick={() => { if (!busy) formInput.current?.click() }}
              onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); if (!busy) formInput.current?.click() } }}
              aria-disabled={!!busy}
              role="button"
              tabIndex="0"
            >
              <input ref={formInput} type="file" accept=".pdf,application/pdf" hidden onChange={(event) => uploadForm(event.target.files[0])} />
              {session?.uploaded_form ? (
                <>
                  <span className="form-ready-icon"><Check size={18} /></span>
                  <strong>{session.uploaded_form.filename}</strong>
                  <small>{session.uploaded_form.page_count} page{session.uploaded_form.page_count !== 1 ? 's' : ''} · {session.uploaded_form.field_count} fillable fields</small>
                  <em>Click or drop another PDF to replace it</em>
                </>
              ) : (
                <>
                  <span className="upload-icon">{busy === 'form-upload' ? <RefreshCw className="spin" /> : <Upload />}</span>
                  <strong>{busy === 'form-upload' ? 'Inspecting form…' : 'Drop an AcroForm PDF here'}</strong>
                  <small>Flat PDFs are not supported in this phase</small>
                </>
              )}
            </div>
            <p className="form-help">Field names, tooltips, types, options and required flags are read directly from the PDF. Recognized identity values are mapped without changing the original layout.</p>
            <div className="page-back"><button disabled={!!busy} onClick={() => goToPage(1)}><ArrowLeft size={15} /> Back to documents</button><span>{session?.documents.length} document{session?.documents.length !== 1 ? 's' : ''} processed</span></div>
          </section>
          )}
        </div>

        {page === 2 && session?.form && schema && (
          <section className="review-shell">
            <div className="review-header">
              <div><span className="step-number"><Check size={16} /></span><div><h2>Review and complete</h2><p>{schema.title}</p></div></div>
              <div className="progress-wrap">
                <span>{requiredCount ? `${completion}% required fields complete` : `${schema.fields.length} fillable fields discovered`}</span>
                <div><i style={{ width: `${requiredCount ? completion : 100}%` }} /></div>
              </div>
            </div>
            {patientField && patientChoices.length > 0 && <div className="patient-selection">
              <label htmlFor="medical-patient">Patient for medical documents</label>
              <select id="medical-patient" value={patientValue?.value || ''} disabled={!!busy} onChange={(event) => updateField(patientField.key, event.target.value)}>
                <option value="">Choose a patient</option>
                {patientValue?.value && !patientChoices.some((option) => option.value === patientValue.value) && <option value={patientValue.value}>{patientValue.value}</option>}
                {patientChoices.map((option) => <option key={option.value} value={option.value}>{option.value} — {[...new Set(option.evidence.map((item) => item.document_name))].join(', ')}</option>)}
              </select>
              <small>Medical dates, hospital details and bills use the selected patient’s documents.</small>
            </div>}
            <div className="review-grid">
              <div className="fields-column">
                {groupedFields.map(([section, fields]) => (
                  <fieldset key={section}>
                    <legend>{section}</legend>
                    <div className="field-grid">
                      {fields.map((field) => {
                        const value = session.form.fields[field.key]
                        const issue = session.form.validation_issues.find((item) => item.field === field.key)
                        const fieldExportError = exportError?.fieldKey === field.key ? exportError.message : null
                        const optionValue = value.selected_option_value ?? value.value
                        const isAddress = Boolean(field.address_line_layout) || field.key === 'address'
                        const addressMax = field.address_line_layout?.max_length ?? (field.max_length || null)
                        const addressCount = isAddress ? addressCharacterCount(value.value, field.address_line_layout?.comb) : null
                        const addressCountId = isAddress ? `address-count-${field.key}` : null
                        const addressOverLimit = isAddress && addressMax != null && addressCount > addressMax
                        const describedBy = [addressCountId, fieldExportError && `export-error-${field.key}`].filter(Boolean).join(' ')
                        const setLocalValue = (nextValue) => setSession((current) => ({ ...current, form: { ...current.form, fields: { ...current.form.fields, [field.key]: { ...value, value: nextValue } } } }))
                        const updateLocal = (event) => {
                          if (!fieldEditBaseline.current.has(field.key)) fieldEditBaseline.current.set(field.key, value.value)
                          setLocalValue(event.target.value)
                        }
                        const commitEdit = (event) => {
                          if (!fieldEditBaseline.current.has(field.key)) return
                          const original = fieldEditBaseline.current.get(field.key)
                          fieldEditBaseline.current.delete(field.key)
                          if (event.target.value.trim() !== original.trim()) updateField(field.key, event.target.value)
                        }
                        const common = { id: `field-${field.key}`, name: `docuvoice_${field.key}`, autoComplete: 'off', value: value.value, disabled: field.read_only, maxLength: field.max_length || undefined, onChange: updateLocal, onBlur: commitEdit, 'aria-invalid': fieldExportError || addressOverLimit ? true : undefined, 'aria-describedby': describedBy || undefined }
                        return (
                          <div key={field.key} className={`field-control ${field.field_type === 'textarea' ? 'wide' : ''}`}>
                            <div className="field-heading">
                              <label htmlFor={`field-${field.key}`}>{field.label}{field.required && <b>*</b>}</label>
                              {isAddress && <small id={addressCountId} className={addressOverLimit ? 'address-count over-limit' : 'address-count'}>
                                {addressMax == null ? `${addressCount} characters` : `${addressCount}/${addressMax}`}
                              </small>}
                            </div>
                            {!field.read_only && (value.options?.length > 1 || (value.options?.length === 1 && value.options[0].value !== optionValue)) && (
                              <div className="conflict-picker" role="radiogroup" aria-label={`Available values for ${field.label}`}>
                                <strong>Choose a value found in your documents</strong>
                                {value.options.map((option) => {
                                  const sourceNames = [...new Set(option.evidence.map((item) => item.document_name))]
                                  const selected = optionValue === option.value
                                  return (
                                    <button
                                      type="button"
                                      role="radio"
                                      aria-checked={selected}
                                      className={selected ? 'conflict-option selected' : 'conflict-option'}
                                      key={`${field.key}-${option.value}`}
                                      onClick={() => updateField(field.key, option.value)}
                                    >
                                      <i>{selected && <Check size={12} />}</i>
                                      <span><b>{option.value}</b><small>From {sourceNames.join(', ')}</small></span>
                                    </button>
                                  )
                                })}
                                <small className="custom-value-hint">Or enter a different value below</small>
                              </div>
                            )}
                            {field.field_type === 'textarea' && <textarea {...common} />}
                            {(field.field_type === 'select' || field.field_type === 'radio') && (
                              <select {...common}>
                                <option value="">Select a value</option>
                                {field.options.map((option) => <option value={option} key={option}>{option}</option>)}
                              </select>
                            )}
                            {field.field_type === 'checkbox' && (
                              <label className="checkbox-control">
                                <input
                                  id={`field-${field.key}`}
                                  type="checkbox"
                                  disabled={field.read_only}
                                  checked={Boolean(value.value)}
                                  onChange={(event) => {
                                    const nextValue = event.target.checked ? (field.options[0] || 'true') : ''
                                    setLocalValue(nextValue)
                                    updateField(field.key, nextValue)
                                  }}
                                />
                                <span>{value.value ? 'Selected' : 'Not selected'}</span>
                              </label>
                            )}
                            {!['textarea', 'select', 'radio', 'checkbox'].includes(field.field_type) && <input {...common} type={field.field_type === 'email' ? 'email' : 'text'} />}
                            <small className={value.source === 'conflict' ? 'source conflict' : 'source'}>
                              {value.source === 'document' && <><FileCheck2 size={12} /> From {value.source_document_name}{value.confidence != null ? ` · OCR ${Math.round(value.confidence * 100)}%` : ''}</>}
                              {value.source === 'default' && 'Selected by default'}
                              {value.source === 'user' && <><Check size={12} /> {value.source_document_name ? `Selected by you from ${value.source_document_name}` : 'Entered and confirmed by you'}</>}
                              {value.source === 'conflict' && <><AlertTriangle size={12} /> Conflicting document values — review required</>}
                              {value.source === 'empty' && (value.mapping_note || 'Not found in uploaded documents')}
                            </small>
                            {value.mapping_note && <button type="button" className="choose-patient-link" onClick={() => document.getElementById('medical-patient')?.focus()}>Choose patient</button>}
                            {issue && (!fieldExportError || issue.code !== 'address_overflow') && <small className={`inline-issue ${issue.severity}`}>{issue.message}</small>}
                            {fieldExportError && <small id={`export-error-${field.key}`} className="inline-issue">{fieldExportError}</small>}
                          </div>
                        )
                      })}
                    </div>
                  </fieldset>
                ))}
              </div>

              <aside className="assistant-card">
                <div className="assistant-title"><span><Headphones size={19} /></span><div><strong>Complete your form</strong><small>Type into the fields or use Gemini voice</small></div></div>
                <div className="assistant-copy"><p>Enter values directly in the form, or tap the floating voice button to speak.</p></div>
                <p className="voice-hint">Voice can edit text, dates and choices. Uploaded photos and signatures fill matching boxes automatically.</p>
                <div className="validation-summary">
                  <strong>Validation</strong>
                  {session.form.validation_issues.length ? <ul>{session.form.validation_issues.slice(0, 4).map((issue, index) => <li key={`${issue.code}-${index}`} className={issue.severity}><AlertTriangle size={14} />{issue.message}</li>)}</ul> : <p><ShieldCheck size={16} /> No issues found</p>}
                </div>
                {exportError && <div className="export-error" role="alert"><AlertTriangle size={16} /><span>{exportError.message}</span></div>}
                <button className="export-button" onClick={openPdf} disabled={!!busy}>{busy === 'export' ? <RefreshCw size={17} className="spin" /> : <Download size={17} />} {busy === 'export' ? 'Preparing preview…' : 'Preview completed PDF'}</button>
              </aside>
            </div>
          </section>
        )}
      </main>
      {page === 2 && session?.form && (
        <div className="voice-dock">
          {(voiceStatus !== 'off' || voiceError) && <div className="voice-popover" aria-live="polite">
            <div className="voice-popover-heading"><strong>{voiceStatus === 'connecting' ? 'Connecting voice…' : voiceStatus === 'off' ? 'Voice unavailable' : voiceStatus === 'speaking' ? 'Gemini is speaking' : 'Listening to you'}</strong><button onClick={() => { liveVoice.current?.stop(); setVoiceError('') }} aria-label="Close voice"><X size={15} /></button></div>
            {voiceError ? <p className="voice-error" role="alert">{voiceError}</p> : <><p>Speak naturally. You can interrupt or ask for a correction.</p>{voiceTranscript.user && <div className="transcript user"><small>You</small>{voiceTranscript.user}</div>}{voiceTranscript.assistant && <div className="transcript"><small>DocuVoice</small>{voiceTranscript.assistant}</div>}</>}
          </div>}
          <button className={`floating-voice ${voiceStatus !== 'off' ? 'active' : ''}`} onClick={toggleVoice} aria-label={voiceStatus === 'off' ? 'Start Gemini Live voice' : 'Stop Gemini Live voice'} aria-pressed={voiceStatus !== 'off'} disabled={voiceStatus === 'off' && !!busy}>
            {voiceStatus === 'connecting' ? <RefreshCw className="spin" size={23} /> : voiceStatus === 'off' ? <Mic size={23} /> : <Square size={21} />}<span>{voiceStatus === 'off' ? 'Talk to fill' : voiceStatus === 'connecting' ? 'Connecting' : 'Stop voice'}</span>
          </button>
        </div>
      )}
      {previewUrl && <div className="preview-backdrop" role="presentation" onClick={() => setPreviewUrl('')}>
        <section className="pdf-preview" role="dialog" aria-modal="true" aria-label="Completed PDF preview" onClick={(event) => event.stopPropagation()}>
          <div className="preview-toolbar"><strong>Completed form</strong><a href={previewUrl} download="docuvoice-completed-form.pdf"><Download size={16} /> Download PDF</a><button autoFocus onClick={() => setPreviewUrl('')} aria-label="Close PDF preview"><X size={20} /></button></div>
          <iframe title="Completed form PDF" src={previewUrl} />
        </section>
      </div>}
      <footer><span><ShieldCheck size={15} /> Local-first document processing</span></footer>
    </div>
  )
}

export default App
