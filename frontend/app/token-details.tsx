import { ChartNoAxesColumn, ChevronDown } from "lucide-react";
import type { PromptFormat, TurnUsage } from "./chat-adapter";

export const formatLabels = { md: "Markdown", og: "ObjectGraph" };
const formats = ["md", "og"] as const;
const agentLabels: Record<string, string> = {
  orchestrator: "Orchestrator",
  railway_assistant: "Railway",
  bus_agent: "Bus",
  flight_agent: "Flight",
  roadway_agent: "Roadway",
};
const number = new Intl.NumberFormat("en-IN");
const percent = new Intl.NumberFormat("en-IN", { style: "percent", maximumFractionDigits: 1 });

function summarize(usage: TurnUsage) {
  return usage.agents.reduce((totals, agent) => {
    totals.calls += agent.model_calls;
    totals.reported += agent.reported_calls;
    totals.compared += agent.compared_calls;
    totals.input += agent.input_tokens;
    totals.output += agent.output_tokens;
    totals.total += agent.total_tokens;
    for (const format of formats) {
      totals.tokens[format] += agent.estimated_instruction_tokens[format];
      totals.characters[format] += agent.instruction_characters[format];
    }
    return totals;
  }, { calls: 0, reported: 0, compared: 0, input: 0, output: 0, total: 0, tokens: { md: 0, og: 0 }, characters: { md: 0, og: 0 } });
}

function InstructionComparison({ totals }: { totals: ReturnType<typeof summarize> }) {
  const { tokens, characters, compared, calls } = totals;
  if (!compared) return <p className="metric-note">An instruction estimate is unavailable for this reply.</p>;

  const largest = Math.max(tokens.md, tokens.og);
  const delta = tokens.md - tokens.og;
  const tokenLabel = Math.abs(delta) === 1 ? "token" : "tokens";
  const relative = tokens.md > 0 ? ` (${percent.format(Math.abs(delta) / tokens.md)})` : "";
  const description = delta === 0
    ? "Both formats use the same estimated number of instruction tokens."
    : `ObjectGraph uses about ${number.format(Math.abs(delta))} ${delta > 0 ? "fewer" : "more"} instruction ${tokenLabel}${relative}.`;
  const coverage = compared === calls ? "" : ` (${compared} of ${calls} observed)`;

  return (
    <>
      <p className="metric-result" data-savings={delta > 0}>{description}</p>
      <dl className="comparison-grid">
        {formats.map((format) => (
          <div className="comparison-tile" data-format={format} key={format}>
            <dt><span className="format-dot" aria-hidden="true" />{formatLabels[format]}</dt>
            <dd className="metric-value">≈{number.format(tokens[format])} <small>tokens</small></dd>
            <dd className="metric-track" aria-hidden="true"><span style={{ width: `${largest ? tokens[format] / largest * 100 : 0}%` }} /></dd>
            <dd className="metric-note">{number.format(characters[format])} characters</dd>
          </div>
        ))}
      </dl>
      <p className="metric-note">Estimated at one token per four characters, rounded up per call. Both formats cover the same {compared === 1 ? "model call" : `${compared} model calls`}{coverage} and include shared guardrails.</p>
    </>
  );
}

function ProviderUsage({ totals, format }: { totals: ReturnType<typeof summarize>; format: PromptFormat }) {
  return (
    <div className="provider-tile">
      <strong>{formatLabels[format]}</strong>
      {totals.reported ? (
        <>
          <dl className="provider-counts">
            <div><dt>Input</dt><dd>{number.format(totals.input)}</dd></div>
            <div><dt>Output</dt><dd>{number.format(totals.output)}</dd></div>
            <div><dt>Total</dt><dd>{number.format(totals.total)}</dd></div>
          </dl>
          <p className="metric-note">Reported for {totals.reported} of {totals.calls} model calls.</p>
        </>
      ) : (
        <p className="metric-note">The provider returned no token counts for this reply.</p>
      )}
    </div>
  );
}

export function TokenDetails({ usage }: { usage: TurnUsage }) {
  const totals = summarize(usage);
  return (
    <section className="token-details" aria-label="Prompt efficiency for this reply">
      <div className="token-heading">
        <h3><ChartNoAxesColumn aria-hidden="true" size={17} /> Prompt efficiency</h3>
        <span className="token-format">Ran with {formatLabels[usage.prompt_format]}</span>
      </div>
      <InstructionComparison totals={totals} />
      <details className="token-breakdown">
        <summary>Actual usage and agent breakdown <ChevronDown aria-hidden="true" size={16} /></summary>
        <div className="token-body">
          <ProviderUsage totals={totals} format={usage.prompt_format} />
          {usage.agents.length > 0 && (
            <ul className="token-agents" aria-label="Usage by agent">
              {usage.agents.map((agent) => (
                <li key={agent.agent}>
                  <strong>{agentLabels[agent.agent] ?? agent.agent}</strong>
                  <span>{agent.model_calls} {agent.model_calls === 1 ? "call" : "calls"}</span>
                  {agent.reported_calls > 0 && <span>{number.format(agent.input_tokens)} actual input tokens</span>}
                  {agent.compared_calls > 0 && (
                    <span>≈{number.format(agent.estimated_instruction_tokens.md)} Markdown · ≈{number.format(agent.estimated_instruction_tokens.og)} ObjectGraph</span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      </details>
    </section>
  );
}
