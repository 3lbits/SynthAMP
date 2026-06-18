export default function HelpIcon({ text }: { text: string }) {
  return (
    <span className="help-icon" data-tip={text} aria-label={text} role="img">
      ?
    </span>
  );
}
