import type { OptionDto, QuestionType } from '../api/types';

const letter = (i: number) => String.fromCharCode(65 + i);

interface Props {
  type: QuestionType;
  options: OptionDto[];
  selected: number[];
  correct: number[];
  reveal: boolean;
  disabled: boolean;
  onPick?: (number: number) => void;
}

/** Options with selection and (optionally) right/wrong marking. */
export function OptionList({ type, options, selected, correct, reveal, disabled, onPick }: Props) {
  return (
    <div className="options" role={type === 'single' ? 'radiogroup' : 'group'}>
      {options.map((o, i) => {
        const isSel = selected.includes(o.number);
        const isRight = correct.includes(o.number);
        let cls = 'option' + (type === 'multiple' ? ' multi' : '');
        let mark = letter(i);
        if (reveal && isRight) {
          cls += ' correct';
          mark = '✓';
        } else if (reveal && isSel) {
          cls += ' wrong';
          mark = '✕';
        } else if (isSel) {
          cls += ' selected';
        }
        return (
          <button
            key={o.number}
            type="button"
            className={cls}
            disabled={disabled}
            role={type === 'single' ? 'radio' : 'checkbox'}
            aria-checked={isSel}
            onClick={() => onPick?.(o.number)}
          >
            <span className="marker" aria-hidden="true">
              {mark}
            </span>
            <span className="pre">{o.text}</span>
          </button>
        );
      })}
    </div>
  );
}
