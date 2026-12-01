import { useMutation, useQuery } from '@tanstack/react-query'
import { useState, type SubmitEvent } from 'react'
import { useNavigate } from 'react-router'

import { Button, ErrorNotice, Field, PageHeader, TextArea } from '@/components/ui'
import { FilePicker } from '@/features/knowledge/FilePicker'
import { createTask, listFiles } from '@/services/api'

const FORMATS = [
  { value: 'pdf', label: 'PDF' },
  { value: 'docx', label: 'Word' },
  { value: 'csv', label: 'CSV' },
  { value: 'json', label: 'JSON' },
] as const

export function NewTaskPage() {
  const navigate = useNavigate()
  const [goal, setGoal] = useState('')
  const [instructions, setInstructions] = useState('')
  const [fileIds, setFileIds] = useState<string[]>([])
  const [approvePlan, setApprovePlan] = useState(true)
  const [formats, setFormats] = useState<string[]>(['pdf'])
  const files = useQuery({ queryKey: ['files', 'picker'], queryFn: () => listFiles({ limit: 50 }) })
  const notReady = fileIds.filter(
    (id) => files.data?.items.find((f) => f.id === id)?.status !== 'READY',
  )

  const create = useMutation({
    mutationFn: () =>
      createTask({
        goal: goal.trim(),
        ...(instructions.trim() ? { instructions: instructions.trim() } : {}),
        file_ids: fileIds,
        settings: { require_plan_approval: approvePlan, export_formats: formats },
      }),
    onSuccess: (task) => void navigate(`/tasks/${task.id}`),
  })

  const goalLength = goal.trim().length
  const canSubmit =
    goalLength >= 10 && formats.length > 0 && notReady.length === 0 && !create.isPending

  function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (canSubmit) create.mutate()
  }

  return (
    <section className="max-w-3xl">
      <PageHeader
        title="New task"
        description="Describe what you need. The Manager agent plans the steps, specialist agents do the work, and the Verification agent checks it before you see a result."
      />
      <form className="space-y-5" onSubmit={onSubmit}>
        <Field label="Goal" hint={`${String(goalLength)} of 4,000 characters, at least 10.`}>
          <TextArea
            name="goal"
            required
            maxLength={4000}
            value={goal}
            placeholder="For example: Analyse the attached sales file and report the three products with the fastest growth."
            onChange={(e) => {
              setGoal(e.target.value)
            }}
          />
        </Field>
        <Field label="Instructions (optional)" hint="Tone, audience, what to include or leave out.">
          <TextArea
            name="instructions"
            maxLength={8000}
            value={instructions}
            onChange={(e) => {
              setInstructions(e.target.value)
            }}
          />
        </Field>
        <FilePicker selected={fileIds} onChange={setFileIds} />
        {notReady.length > 0 ? (
          <p className="text-sm text-muted">Waiting for selected files to finish processing.</p>
        ) : null}
        <fieldset className="rounded border border-line p-3">
          <legend className="px-1 text-sm font-medium">Result formats</legend>
          <div className="flex flex-wrap gap-4">
            {FORMATS.map((f) => (
              <label key={f.value} className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={formats.includes(f.value)}
                  onChange={() => {
                    setFormats((cur) =>
                      cur.includes(f.value) ? cur.filter((x) => x !== f.value) : [...cur, f.value],
                    )
                  }}
                />
                {f.label}
              </label>
            ))}
          </div>
        </fieldset>
        <label className="flex items-start gap-2 text-sm">
          <input
            type="checkbox"
            className="mt-1"
            checked={approvePlan}
            onChange={(e) => {
              setApprovePlan(e.target.checked)
            }}
          />
          <span>
            <span className="font-medium">Let me approve the plan before work starts</span>
            <span className="block text-muted">
              Sensitive tool actions always ask for approval, whatever this is set to.
            </span>
          </span>
        </label>
        {create.isError ? <ErrorNotice error={create.error} title="Task not created" /> : null}
        <Button type="submit" disabled={!canSubmit}>
          {create.isPending ? 'Starting…' : 'Start task'}
        </Button>
      </form>
    </section>
  )
}
