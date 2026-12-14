import { fireEvent, screen } from '@testing-library/react'

/** Anything with getByLabelText: `screen`, or `within(dialog)`. */
type LabelQueries = { getByLabelText: (label: RegExp) => HTMLElement }

/** The two halves of an IstDateTimeInput, found from its visible label (which names the date input). */
export function istDateTimeInputs(label: RegExp, container: LabelQueries = screen) {
  const date = container.getByLabelText(label) as HTMLInputElement
  const time = document.getElementById(`${date.id}-time`) as HTMLInputElement
  return { date, time }
}

/** Fills an IstDateTimeInput with an IST wall clock "YYYY-MM-DDTHH:mm" ('' clears both halves). */
export function setIstDateTime(label: RegExp, value: string, container: LabelQueries = screen) {
  const { date, time } = istDateTimeInputs(label, container)
  fireEvent.change(date, { target: { value: value.slice(0, 10) } })
  fireEvent.change(time, { target: { value: value.slice(11, 16) } })
}
