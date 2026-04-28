# Formula Execution Implementation Plan

## Goal

Build a formula execution layer behind chat so when a user asks:

- "Calculate Sharpe ratio for this fund"
- "If annual return is 14%, risk-free rate is 6%, and volatility is 8%, what is the Sharpe ratio?"
- "What if beta becomes 0.9?"

the system maps the request to an exact deterministic function, executes it, and returns the result in a chat-friendly explanation.

## Core Principle

The LLM should not invent formulas or compute numeric outputs by itself.

Use the LLM only for:

- intent detection
- formula name extraction
- input extraction from natural language
- response phrasing

Use deterministic code only for:

- formula selection
- input validation
- data lookup
- numeric computation

## Phase 1 Scope

Implement direct formula execution for user-provided values.

Initial formulas:

- CAGR
- Sharpe Ratio
- Sortino Ratio
- Beta
- Alpha
- Max Drawdown

This phase should support prompts like:

- "Calculate Sharpe ratio for return 14%, risk-free rate 6%, volatility 8%"
- "Compute CAGR for start NAV 100, end NAV 160, over 5 years"
- "What is max drawdown for this NAV series?"

## Phase 2 Scope

Support fund-backed execution using existing fund data.

Examples:

- "Calculate Sharpe for HDFC Flexi Cap Fund"
- "Calculate beta for this fund against Nifty 50"
- "Give me max drawdown for scheme code 123947"

This phase will:

- resolve fund identifier
- fetch DB metrics or NAV history
- fetch benchmark data if needed
- derive missing inputs
- execute the formula

## Proposed Files

### 1. Formula Catalog

Create:

- [formula_catalog.py](/d:/Neurostack/Finchat/backend_aws/formula_catalog.py)

Purpose:

- central registry of supported formulas
- maps formula IDs to exact deterministic functions
- defines required inputs, aliases, units, and examples

Suggested structure:

```python
FORMULA_CATALOG = {
    "sharpe_ratio": {
        "display_name": "Sharpe Ratio",
        "function": DeterministicFormulas.calculate_sharpe_ratio,
        "required_inputs": ["annual_return", "risk_free_rate", "annual_sd"],
        "optional_inputs": [],
        "aliases": ["sharpe", "sharpe ratio", "risk adjusted return"],
        "unit": "ratio",
    }
}
```

### 2. Formula Parser

Create:

- [formula_parser.py](/d:/Neurostack/Finchat/backend_aws/formula_parser.py)

Purpose:

- detect whether the user is asking for a formula execution
- map natural language to exact `formula_id`
- extract raw inputs from prompt
- detect execution mode:
  - `direct_input`
  - `fund_lookup`

Suggested output:

```python
{
    "intent": "formula_execution",
    "formula_id": "sharpe_ratio",
    "mode": "direct_input",
    "inputs": {
        "annual_return": "14%",
        "risk_free_rate": "6%",
        "annual_sd": "8%"
    }
}
```

### 3. Formula Executor

Create:

- [formula_executor.py](/d:/Neurostack/Finchat/backend_aws/formula_executor.py)

Purpose:

- validate required inputs
- normalize values
- call deterministic function
- build structured output

Responsibilities:

- convert `%` strings into decimals where needed
- validate numeric ranges
- support direct-input mode
- support fund-backed mode later

Suggested output:

```python
{
    "formula_id": "sharpe_ratio",
    "inputs_used": {
        "annual_return": 0.14,
        "risk_free_rate": 0.06,
        "annual_sd": 0.08
    },
    "result": 1.0,
    "steps": [
        "(0.14 - 0.06) / 0.08",
        "0.08 / 0.08",
        "1.0"
    ]
}
```

### 4. Chat Formatter

Either add to `formula_executor.py` or create:

- [formula_formatter.py](/d:/Neurostack/Finchat/backend_aws/formula_formatter.py)

Purpose:

- convert structured result into chat-friendly text

Example response:

```text
Using the Sharpe Ratio formula:

Sharpe = (Annual Return - Risk-Free Rate) / Annual Volatility
Sharpe = (14.00% - 6.00%) / 8.00%
Sharpe = 1.00

Interpretation: A Sharpe ratio of 1.00 means 1 unit of excess return per unit of risk.
```

## Existing Functions to Reuse

Primary source:

- [deterministic_formulas.py](/d:/Neurostack/Finchat/backend_aws/utils/deterministic_formulas.py)

Functions already available:

- `calculate_cagr`
- `calculate_standard_deviation`
- `calculate_sharpe_ratio`
- `calculate_sortino_ratio`
- `calculate_beta`
- `calculate_alpha`
- `calculate_max_drawdown`
- `calculate_tracking_error`

Additional reusable logic:

- fund metrics derivation in [amfi_service.py](/d:/Neurostack/Finchat/backend_aws/services/amfi_service.py)
- benchmark alignment in [amfi_service.py](/d:/Neurostack/Finchat/backend_aws/services/amfi_service.py)

## Execution Modes

### Mode A: Direct Input

Example:

- "Calculate Sharpe ratio for return 14%, risk-free rate 6%, volatility 8%"

Flow:

1. Parse formula ID
2. Parse input values
3. Normalize values
4. Validate required inputs
5. Execute formula
6. Return formatted result

### Mode B: Fund Lookup

Example:

- "Calculate Sharpe for scheme code 123947"

Flow:

1. Validate scheme code input
2. Fetch existing metrics or NAV history
3. Derive missing inputs
4. Execute formula
5. Return formatted result

## Input Normalization Rules

Build explicit normalization rules to avoid ambiguity.

Examples:

- `"14%"` -> `0.14`
- `"8"` for volatility may need formula-specific interpretation
- NAV values stay absolute unless formula requires returns
- years should be converted to numeric float or int

Recommended helper functions:

- `parse_percentage`
- `parse_decimal`
- `parse_years`
- `parse_nav_series`

## Formula Mapping Rules

Use explicit alias mapping, not fuzzy execution.

Example:

- `"sharpe"` -> `sharpe_ratio`
- `"cagr"` -> `cagr`
- `"max drawdown"` -> `max_drawdown`
- `"alpha"` -> `alpha`
- `"beta"` -> `beta`

If ambiguous:

- ask a short follow-up
- do not guess

Example:

- `"calculate stability"` could refer to:
  - rolling consistency score
  - composite stability score

In that case, ask the user which one they mean.

## Chat Integration

Primary integration point:

- [mf_agent.py](/d:/Neurostack/Finchat/backend_aws/agents/mf_agent.py)

Add a pre-answer branch:

1. inspect user prompt
2. detect formula execution intent
3. call formula parser
4. call executor
5. return deterministic result

Fallback:

- if parsing fails, continue with normal chat flow

## API Endpoint

Add endpoint in:

- [main.py](/d:/Neurostack/Finchat/backend_aws/main.py)

Suggested route:

- `POST /api/v1/analytics/formula-execute`

### Direct Input Payload

```json
{
  "formula_id": "sharpe_ratio",
  "mode": "direct_input",
  "inputs": {
    "annual_return": "14%",
    "risk_free_rate": "6%",
    "annual_sd": "8%"
  }
}
```

### Fund Lookup Payload

```json
{
  "formula_id": "sharpe_ratio",
  "mode": "fund_lookup",
  "scheme_code": "123947"
}
```

## Testing Plan

Create tests for:

- formula alias mapping
- direct input parsing
- percentage normalization
- missing input validation
- correct deterministic outputs
- fund-backed execution

Suggested test files:

- [test_formula_catalog.py](/d:/Neurostack/Finchat/backend_aws/tests/test_formula_catalog.py)
- [test_formula_executor.py](/d:/Neurostack/Finchat/backend_aws/tests/test_formula_executor.py)
- [test_formula_parser.py](/d:/Neurostack/Finchat/backend_aws/tests/test_formula_parser.py)

## MVP Delivery Plan

### Step 1

Create formula catalog and executor.

Deliverables:

- `formula_catalog.py`
- `formula_executor.py`
- direct function execution with hardcoded inputs

### Step 2

Add parser for user prompts.

Deliverables:

- `formula_parser.py`
- direct-input prompt mapping

### Step 3

Wire formula execution into chat agent.

Deliverables:

- integration in `mf_agent.py`
- deterministic chat response for formula requests

### Step 4

Add API endpoint.

Deliverables:

- `/api/v1/analytics/formula-execute`

### Step 5

Add fund-backed calculations.

Deliverables:

- scheme code validation
- DB/NAV/benchmark-backed formula execution

## Recommended First Formulas

Start with:

- Sharpe Ratio
- CAGR
- Max Drawdown
- Beta
- Alpha

These are already supported by current deterministic logic and will provide a strong first version.

## Example End-State User Experience

User:

- "Calculate Sharpe ratio if annual return is 14%, risk-free rate is 6%, and volatility is 8%"

Assistant:

```text
Using the Sharpe Ratio formula:

Sharpe = (Annual Return - Risk-Free Rate) / Annual Volatility
Sharpe = (14.00% - 6.00%) / 8.00%
Sharpe = 1.00

Interpretation: This implies 1 unit of excess return per unit of risk.
```

User:

- "What if HDFC Flexi Cap Fund volatility falls to 10%?"

Assistant:

```text
Please provide a scheme code for fund-backed formula calculations.

Name-based matching is intentionally disabled to avoid incorrect fund resolution.
```

## Final Recommendation

Implement this in phases and keep formula execution deterministic from day one.

Do not let the model invent formulas, substitute missing variables silently, or produce numeric outputs without traceable code execution.
