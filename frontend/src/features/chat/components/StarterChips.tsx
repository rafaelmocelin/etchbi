import { Button } from '@/components/ui/button'
import { ArrowRight } from 'lucide-react'

interface StarterChipsProps {
  questions: string[]
  onPick: (question: string) => void
}

export function StarterChips({ questions, onPick }: StarterChipsProps) {
  return (
    <div>
      {questions.map((q) => (
        <Button variant="ghost"
          key={q}
          type="button"
          className="cx-starter"
          aria-label={q}
          onClick={() => onPick(q)}
        >
          <span style={{ flex: 1 }}>{q}</span>
          <span className="cx-starter__go" aria-hidden="true">
            <ArrowRight size={14} />
          </span>
        </Button>
      ))}
    </div>
  )
}
