"""AI Agent for conversational mutual fund guidance and general financial chat"""

import logging
from typing import List, Optional, Dict, Tuple, Any
import os
import asyncio
from datetime import datetime
from dotenv import load_dotenv
import re
import numpy as np
import json
from groq import Groq

from models.recommendation import MutualFundRecommendation, FundMetrics
from services.amfi_service import AmfiService
from services.analytics_service import AnalyticsService
from services.rag_service import rag_service
from utils.deterministic_formulas import DeterministicFormulas
from utils.compliance_logic import MFComplianceEnforcement

load_dotenv()

logger = logging.getLogger(__name__)


class MutualFundAgent:
    """Conversational AI agent with strict Extract-Filter-Rank logic"""
    
    def __init__(self, amfi_service: Optional[AmfiService] = None):
        """Initialize the agent"""
        self.amfi_service = amfi_service or AmfiService()
        self.analytics_service = AnalyticsService(amfi_service=self.amfi_service)
        self.llm = None
        self._initialize_llm()
    
    def _initialize_llm(self):
        """Initialize Groq LLM client"""
        try:
            api_key = os.getenv('GROQ_API_KEY')
            if not api_key:
                logger.warning("GROQ_API_KEY missing")
                self.llm = None
                return
            
            self.llm = Groq(api_key=api_key)
            self.model = "llama-3.3-70b-versatile"
            logger.info(f"Groq LLM initialized: {self.model}")
        except Exception as e:
            logger.error(f"Groq init error: {e}")
            self.llm = None

    async def get_response(self, user_prompt: str, manual_modules: Optional[List[int]] = None) -> Dict[str, Any]:
        """Main entry point: Extract -> Filter -> Rank -> Display"""
        logger.info(f"🛡️ Compliance Engine checking: {user_prompt[:60]}...")
        
        try:
            # ── 🚨 STRICT COMPLIANCE: Advisory Intent Blocking 🚨 ──
            # Rejects queries using words like 'top', 'best', 'picks', etc.
            # This check happens BEFORE LLM or anything else to ensure zero-risk.
            blocking_message = MFComplianceEnforcement.detect_advisory_intent_blocking(user_prompt)
            if blocking_message:
                logger.warning(f"🛡️ Advisory block triggered: {user_prompt[:50]}")
                return {
                    "response": blocking_message,
                    "recommendations": [],
                    "type": "chat"
                }

            # ── Edge Case 1: Greeting Detection ──
            u_stripped = user_prompt.strip().lower().rstrip('!?.,')
            greeting_tokens = {
                'hi', 'hello', 'hey', 'hii', 'hiii', 'helo', 'hola',
                'good morning', 'good afternoon', 'good evening',
                'namaste', 'sup', 'yo', 'howdy', 'greetings',
                'hi there', 'hello there', 'hey there',
            }
            if u_stripped in greeting_tokens:
                return {
                    "response": "Hi there! 👋 I am your Mutual Fund Research Assistant. I can help you **list** or **show** funds based on objective performance data. Try asking me to 'list funds with CAGR > 15%' or 'show Liquid funds'.",
                    "recommendations": [],
                    "type": "chat"
                }

            # ── Edge Case 2: Off-Topic / Out-of-Scope Detection ──
            finance_keywords = [
                'fund', 'mutual', 'invest', 'sip', 'nav', 'return', 'cagr',
                'equity', 'debt', 'hybrid', 'liquid', 'elss', 'gilt',
                'risk', 'sharpe', 'sortino', 'alpha', 'beta', 'drawdown',
                'portfolio', 'nifty', 'sensex', 'stock', 'market',
                'dividend', 'idcw', 'growth', 'direct', 'regular',
                'amc', 'amfi', 'sebi', 'expense ratio', 'aum',
                'large cap', 'mid cap', 'small cap', 'flexi', 'sectoral',
                'finance', 'financial', 'money', 'wealth', 'saving',
                'tax', 'capital gain', 'inflation', 'interest', 'bond',
                'lumpsum', 'lump sum', 'redemption', 'switch', 'index',
                'recommend', 'suggest', 'compare', 'best', 'top',
                'low risk', 'high risk', 'medium risk',
                'performance', 'volatility', 'benchmark', 'scheme',
                'show', 'list', 'about', 'details',
            ]
            u_lower = user_prompt.lower()
            is_finance_related = any(kw in u_lower for kw in finance_keywords) or bool(re.search(r'\b\d{6}\b', user_prompt))

            # Only reject if it's clearly off-topic AND not a very short prompt
            # (short prompts like single words could be fund names)
            if not is_finance_related and len(user_prompt.split()) >= 3:
                logger.info(f"🚫 Off-topic query detected: {user_prompt[:50]}")
                return {
                    "response": "I'm your mutual fund assistant, so I can only help with questions related to mutual funds and investments. 😊 Feel free to ask me about fund recommendations, performance comparisons, risk analysis, or any finance-related topic!",
                    "recommendations": [],
                    "type": "chat"
                }

            # Step 1: Extract Features
            intent = await self._parse_user_intent(user_prompt)
            
            # If manual modules requested from UI, override the LLM's choice
            if manual_modules is not None:
                # Rule: Block restricted modules (10, 14, 15)
                restricted_ids = {10, 14, 15}
                filtered_modules = [m for m in manual_modules if m not in restricted_ids]
                
                if len(filtered_modules) != len(manual_modules):
                    blocked = set(manual_modules) & restricted_ids
                    logger.warning(f"⚠️ Administrative Safety: Blocked restricted modules {blocked} from manual request.")
                
                intent['compliance_modules'] = filtered_modules
                
            logger.info(f"🧠 Detected Features: {intent}")

            # ── 🚨 UNSUPPORTED REQUIREMENT BLOCKING 🚨 ──
            # If the user asks for something we can't process (e.g. category average, PE ratio, etc.)
            unsupported = intent.get('unsupported_filters', [])
            if unsupported and intent.get('need-rec', False):
                logger.warning(f"🛡️ Unsupported requirements detected: {unsupported}")
                rag_context = rag_service.query_knowledge(user_prompt, top_k=2)
                educational_note = self._build_unsupported_filter_education(unsupported, rag_context)
                unsupported_msg = (
                    "I noticed you've requested to filter by: " + ", ".join([f"**'{u}'**" for u in unsupported]) + ". "
                    "\n\nCurrently, my system primarily supports direct filtering based on **individual scheme performance** (like CAGR, Sharpe, Nav, or AUM). "
                    "The specific filters you mentioned are not yet available in our quantitative parsing engine. "
                    "\n\n**To ensure data accuracy, I cannot process this request with missing constraints.** "
                    "Please try your search again using supported metrics like CAGR or Category names."
                )
                if educational_note:
                    unsupported_msg += "\n\n" + educational_note
                return {
                    "response": MFComplianceEnforcement.get_compliance_disclaimer() + unsupported_msg,
                    "recommendations": [],
                    "type": "chat"
                }

            if intent.get('need-rec', False):
                # ── Derive the enabled module list from intent ──
                # Mandatory core modules usually forced, except for direct search
                mandatory_set = {1, 4, 5, 7, 12, 16, 17}
                enabled_modules = list(set(intent.get('compliance_modules', [1, 4, 5, 7, 12, 16, 17])) | mandatory_set)

                # Consolidate direct search flag
                is_direct_search = bool(intent.get('codes') or intent.get('fund_names'))

                # ── Module 17: Pre-filter conflict detection (blocking) ──
                # Bypass if direct name/code search (User request: names/codes bypass compliance)
                conflict_warnings = []
                if not is_direct_search:
                    conflict_warnings = MFComplianceEnforcement.detect_filter_conflicts(intent)
                
                if conflict_warnings:
                    conflict_msg = (
                        "⚠️ **Filter Conflict Detected**\n\n"
                        + "\n".join(f"• {w}" for w in conflict_warnings)
                        + "\n\nPlease revise your filters and try again."
                    )
                    return {
                        "response": MFComplianceEnforcement.get_compliance_disclaimer() + conflict_msg,
                        "recommendations": [],
                        "type": "chat"
                    }

                if not is_direct_search and 5 in enabled_modules:
                    period_result = MFComplianceEnforcement.validate_period_alignment(intent)
                    if period_result.get("warnings"):
                        period_msg = (
                            "⚠️ **Period Alignment Error**\n\n"
                            + "\n".join(f"• {w}" for w in period_result["warnings"])
                            + "\n\nPlease use one aligned evaluation window per query."
                        )
                        return {
                            "response": MFComplianceEnforcement.get_compliance_disclaimer() + period_msg,
                            "recommendations": [],
                            "type": "chat"
                        }

                # Step 2: Filter Funds
                if is_direct_search:
                    # Direct Search Path: No need to fetch universe or run AnalyticsService
                    logger.info("📍 Direct name/code search - bypassing universe fetch and analytics screening.")
                    filtered_candidates = self._filter_funds([], intent)
                else:
                    # Informational/Screener Path: Fetch universe and try AnalyticsService
                    all_funds = await self._get_amfi_funds(limit=15000)
                    try:
                        screen_payload = self._build_screen_payload(intent)
                        screen_result = await self.analytics_service.run_advanced_screen(
                            category=screen_payload["category"],
                            rules=screen_payload["rules"],
                            limit=15000,
                            sort_by=screen_payload["sort_by"],
                            sort_order=screen_payload["sort_order"],
                            universe=all_funds,
                        )
                        screened = screen_result.get("funds", []) if screen_result else []
                        if screened:
                            all_funds = screened
                            logger.info(f"Analytics screen pre-filtered candidates: {len(screened)}")
                    except Exception as e:
                        logger.warning(f"Analytics pre-screen failed; using fallback filter: {e}")
                    
                    # Pass enabled_modules into intent so _filter_funds → apply_compliance_stack
                    # picks them up automatically.
                    intent['compliance_modules'] = enabled_modules
                    filtered_candidates = self._filter_funds(all_funds, intent)
                logger.info(f"🎯 Filtered to {len(filtered_candidates)} candidates")

                if not filtered_candidates:
                    # Specific message for name/code misses
                    if intent.get('fund_names') or intent.get('codes'):
                        msg = "no fund found either enter schemacode like that"
                    else:
                        reasons = []
                        if intent.get('min_cagr'):       reasons.append(f"CAGR > {intent['min_cagr']:.0%}")
                        if intent.get('min_return_1y'):  reasons.append(f"1Y Return > {intent['min_return_1y']:.0%}")
                        if intent.get('fundtype') and intent['fundtype'] != 'any':
                            reasons.append(f"category: {intent['fundtype']}")

                        reason_str = " and ".join(reasons)
                        msg = f"I couldn't find any mutual funds matching {reason_str} in my current database."
                    
                    if 'cagr' in user_prompt.lower() or 'carg' in user_prompt.lower():
                        msg += " Note: I am currently synchronizing deep performance metrics. Try searching by fund name or general category for now."

                    # Surface any period-alignment warnings even on empty results
                    period_warnings = []
                    if 5 in enabled_modules:
                        period_result = MFComplianceEnforcement.validate_period_alignment(intent)
                        period_warnings = period_result.get("warnings", [])
                    if period_warnings:
                        msg = "\n".join(f"ℹ️ {w}" for w in period_warnings) + "\n\n" + msg

                    return {
                        "response": msg,
                        "recommendations": [],
                        "type": "chat"
                    }

                # Step 3: Calculate Metrics & Rank
                num_to_show = intent.get('no of recommendation', 5)
                recommendations = await self._rank_and_select_funds(filtered_candidates, num_to_show, intent)

                if not recommendations:
                    return {
                        "response": "No funds matching your exact criteria were found after applying all compliance and metric filters.",
                        "recommendations": [],
                        "type": "chat"
                    }
                    
                # Step 4: Display/Respond
                chat_text = await self._generate_conversational_reply(user_prompt, intent, True)

                # Prepend Module 5 (period alignment) warnings if present
                # Warnings are attached to each fund — extract from first fund if available
                period_warnings = []
                if recommendations and 5 in enabled_modules:
                    # Check from the first returned fund dict (already processed)
                    period_result = MFComplianceEnforcement.validate_period_alignment(intent)
                    period_warnings = period_result.get("warnings", [])
                if period_warnings:
                    warn_block = "\n".join(f"ℹ️ {w}" for w in period_warnings)
                    chat_text = warn_block + "\n\n" + chat_text

                return {
                    "response": chat_text,
                    "recommendations": recommendations,
                    "type": "recommendation"
                }
            else:
                # General Chat Flow
                chat_text = await self._generate_conversational_reply(user_prompt, intent, False)
                return {
                    "response": chat_text,
                    "recommendations": [],
                    "type": "chat"
                }

        except Exception as e:
            logger.error(f"Chatbot Error: {e}")
            import traceback
            logger.error(traceback.format_exc())
            return {
                "response": "I encountered an error analyzing the mutual fund data. Please try again or rephrase your request.",
                "recommendations": [],
                "type": "error"
            }

    def _build_screen_payload(self, intent: Dict[str, Any]) -> Dict[str, Any]:
        """Builds advanced-screen payload from parsed intent for AnalyticsService."""
        rules: List[Dict[str, Any]] = []

        def add_rule(metric: str, operator: str, value: Any):
            if value is None:
                return
            rules.append({"metric": metric, "operator": operator, "value": float(value)})

        add_rule("nav", ">=", intent.get("min_nav"))
        add_rule("nav", "<=", intent.get("max_nav"))
        add_rule("cagr", ">=", intent.get("min_cagr"))
        add_rule("sharpe", ">=", intent.get("min_sharpe"))
        add_rule("sortino", ">=", intent.get("min_sortino"))
        add_rule("alpha", ">=", intent.get("min_alpha"))
        add_rule("std_dev", "<=", intent.get("max_std_dev"))
        add_rule("beta", "<=", intent.get("max_beta"))
        add_rule("beta", ">=", intent.get("min_beta"))
        add_rule("max_drawdown", "<=", intent.get("max_drawdown"))
        add_rule("downside_risk", "<=", intent.get("max_downside_risk"))
        add_rule("rolling_return_1y_avg", ">=", intent.get("min_rolling_return_1y_avg"))
        add_rule("aum", ">=", intent.get("min_aum"))
        add_rule("aum", "<=", intent.get("max_aum"))
        add_rule("return_1y", ">=", intent.get("min_return_1y"))
        add_rule("return_1y", "<=", intent.get("max_return_1y"))

        for y in range(1, 11):
            key = f"min_return_{y}y"
            if intent.get(key) is not None:
                add_rule(f"return_{y}y", ">=", intent.get(key))

        category = None if intent.get("fundtype", "any") == "any" else intent.get("fundtype")
        return {
            "category": category,
            "rules": rules,
            "sort_by": "return_1y" if intent.get("return_period") in (None, 1) else f"return_{intent.get('return_period')}y",
            "sort_order": "desc",
        }

    async def _parse_user_intent(self, user_prompt: str) -> Dict[str, Any]:
        """Extract user features using LLM with JSON format and keyword fallback"""
        system_msg = "You are a financial intent extractor. Output ONLY valid JSON."
        prompt = f"""Break down this query into these properties:
Query: "{user_prompt}"

Return JSON:
{{
  "no of recommendation": (int, default 5),
  "fundtype": (str: "equity", "debt", "hybrid", "liquid", "elss", "any"),
  "risktype": (str: "low", "medium", "high"),
  "min_nav": (float or null),
  "max_nav": (float or null),
  "min_return_1y": (float or null),
  "max_return_1y": (float or null),
  "min_cagr": (float or null),
  "min_sharpe": (float or null),
  "min_sortino": (float or null),
  "min_alpha": (float or null),
  "max_std_dev": (float or null),
  "max_beta": (float or null),
  "min_beta": (float or null),
  "max_drawdown": (float or null),
  "max_downside_risk": (float or null),
  "min_rolling_return_1y_avg": (float or null),
  "min_aum": (float or null, AUM in Crores),
  "max_aum": (float or null, AUM in Crores),
  "return_period": (int: 1, 3, 5, 10 or null),
  "plan_type": (str: "direct" or "regular", default "direct"),
  "variant_type": (str: "growth" or "idcw", default "growth"),
  "compliance_modules": (list of int: 1=Active, 2=Purity, 3=Plans, 4=History, 5=Alignment, 7=NullCheck, 12=Drawdown, 16=Advisory, 17=Conflicts, default [1, 4, 5, 7, 12, 16, 17]),
  "need-rec": (bool, set True if user wants to SEE specific funds including compare/vs queries),
  "codes": (list of str: 6 digit scheme codes if present in query),
  "fund_names": (list of str: ALL specific mutual fund names mentioned in query  For 'Show me HDFC Mid Cap' return ["HDFC Mid Cap"] — include both sides of compare/vs/with, e.g. for 'Compare HDFC Midcap with Nippon Small Cap' return ["HDFC Midcap Opportunities", "Nippon India Small Cap"]),
  "is_comparison": (bool, True if user asks to compare/vs two or more specific funds),
  "unsupported_filters": (list of str: any filter constraints like 'category average', 'PE ratio', 'Exit load', etc. that don't match the keys above)
}}"""

        # Pre-process: detect common patterns for single fund names if LLM extraction might be weak
        show_patterns = [
            r"(?:show me|show|list|get|tell me about|what about|details of|details for|about)\s+([A-Za-z0-9][A-Za-z0-9\s&.#-]{3,50})(?:\s+fund)?\s*$",
            r"^([A-Za-z0-9][A-Za-z0-9\s&.#-]{5,50})\s+(?:details|metrics|performance|returns)\s*$",
        ]
        regex_extracted_names = []
        for p in show_patterns:
            m = re.search(p, user_prompt, re.IGNORECASE)
            if m:
                regex_extracted_names.append(m.group(1).strip())

        try:
            raw_resp = self.llm.chat.completions.create(
                messages=[
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": prompt}
                ],
                model=self.model,
                max_tokens=250,
                temperature=0.1
            ).choices[0].message.content.strip()
            
            logger.info(f"🤖 LLM Raw Output:\n{raw_resp}")
            
            # Default intent
            intent = {
                'no of recommendation': 5,
                'fundtype': 'any',
                'risktype': 'any',
                'min_nav': None,
                'max_nav': None,
                'min_return_1y': None,
                'max_return_1y': None,
                'min_cagr': None,
                'min_sharpe': None,
                'min_sortino': None,
                'min_alpha': None,
                'max_std_dev': None,
                'max_beta': None,
                'min_beta': None,
                'max_drawdown': None,
                'max_downside_risk': None,
                'min_rolling_return_1y_avg': None,
                'min_aum': None,
                'max_aum': None,
                'return_period': None,
                'plan_type': 'direct',
                'variant_type': 'growth',
                'compliance_modules': [1, 4, 5, 7, 12, 16, 17],
                'need-rec': False,
                'codes': [],
                'fund_names': [],
                'is_comparison': False,
                'unsupported_filters': [],
                'raw_query': user_prompt
            }
            # 1. Try JSON Parsing
            try:
                # Clean markdown blocks if present
                clean_json = re.sub(r'```json\s*|\s*```', '', raw_resp)
                json_match = re.search(r'\{.*\}', clean_json, re.DOTALL)
                if json_match:
                    parsed = json.loads(json_match.group(0))
                    for k in intent:
                        if k in parsed:
                            intent[k] = parsed[k]
                    
                    # Ensure numeric types and normalization
                    percentage_cols = [
                        'min_return_1y', 'max_return_1y', 'min_cagr', 
                        'min_alpha', 'max_drawdown', 'max_downside_risk', 
                        'min_rolling_return_1y_avg'
                    ]
                    for y in range(1, 11):
                        percentage_cols.append(f'min_return_{y}y')

                    for col in ['min_nav', 'max_nav', 'min_aum', 'max_aum'] + percentage_cols:
                        if intent.get(col) is not None:
                            try: 
                                val = float(intent[col])
                                # Normalization for percentages (if user/LLM puts 8.0 instead of 0.08)
                                if col in percentage_cols and val > 1.0:
                                    val = val / 100.0
                                intent[col] = val
                            except: 
                                intent[col] = None
            except Exception as eje:
                logger.warning(f"JSON parse failed: {eje}")

            # 2. Keyword Fallback (Always run to complement/fix LLM bias)
            low_resp = raw_resp.lower()
            u_low = user_prompt.lower()
            
            # Categories of keywords
            strict_rec_keywords = ['suggest', 'recommend', 'top', 'best', 'give me', 'list of', 'show', 'list', 'details for', 'details of']
            metric_keywords = ['>', '<', 'return', 'nav', 'cagr', 'carg', 'sharpe']
            # Note: 'compare' removed from info_keywords — handled specially below
            info_keywords = ['difference', 'what is', 'how to', 'explain']
            compare_keywords = ['compare', ' vs ', ' versus ', ' with ', ' and ']
            forced_no_rec = ['no recommendation', 'not need', 'normal question', 'just info']

            is_info = any(x in u_low for x in info_keywords)
            is_forced_no = any(x in u_low for x in forced_no_rec)
            is_strict_rec = any(x in u_low for x in strict_rec_keywords)
            has_metric = any(x in u_low for x in metric_keywords)
            is_compare = any(x in u_low for x in compare_keywords)
            has_regex_names = len(regex_extracted_names) > 0

            logger.info(f"🔍 Keyword Analysis: is_info={is_info}, is_strict_rec={is_strict_rec}, has_metric={has_metric}, is_compare={is_compare}, has_regex_names={has_regex_names}")

            # ── Comparison Keyword Regex: extract both fund names from compare/vs queries ──
            # Handles: "Compare X with Y", "X vs Y", "X versus Y", "Show me X and Y"
            if is_compare and not intent.get('fund_names'):
                # Skip leading filler words (compare, show me, get, etc.) then capture Fund A and Fund B
                compare_pattern = r'(?:compare|show\s+me|show|get|display)?\s*([A-Za-z][A-Za-z0-9 &]+?)\s+(?:vs\.?|versus|with|and)\s+([A-Za-z][A-Za-z0-9 &]+?)(?:\s*fund)?\s*$'
                cm = re.search(compare_pattern, user_prompt, re.IGNORECASE)
                if cm:
                    extracted = [cm.group(1).strip(), cm.group(2).strip()]
                    # Remove leading filler words that may have been captured
                    filler = {'me', 'the', 'a', 'an', 'fund', 'this', 'those', 'these', 'show', 'get'}
                    cleaned = []
                    for n in extracted:
                        words = n.split()
                        # Drop leading words that are filler
                        while words and words[0].lower() in filler:
                            words = words[1:]
                        n = ' '.join(words).strip()
                        if len(n) > 4:
                            cleaned.append(n)
                    if len(cleaned) >= 2:
                        existing = intent.get('fund_names', [])
                        intent['fund_names'] = list(dict.fromkeys(existing + cleaned))
                        logger.info(f"📍 Comparison regex extracted names: {intent['fund_names']}")

            if is_forced_no or is_info:
                # If they explicitly ask for info, default to False even if metrics are mentioned
                if not (is_strict_rec or has_regex_names):
                    intent['need-rec'] = False
            elif is_strict_rec or has_metric or is_compare or has_regex_names:
                # Only force True if it looks like a real query for funds
                intent['need-rec'] = True
            
            # Ensure LLM didn't hallucinate True for a short informational query
            # But allow if they use strict keywords or show metric intent
            if len(user_prompt.split()) < 4 and not is_strict_rec and not has_metric:
                intent['need-rec'] = False
            
            if not intent.get('fundtype') or intent['fundtype'] == 'any':
                for t in ['equity', 'debt', 'hybrid', 'liquid', 'elss', 'gilt', 'large cap', 'mid cap', 'small cap']:
                    if t in u_low: intent['fundtype'] = t
            
            if not intent.get('risktype') or intent['risktype'] == 'any':
                for r in ['low', 'medium', 'high']:
                    if r in u_low: intent['risktype'] = r
            
            # 3. Numeric Regex Fallback (Safety net)
            if intent.get('min_nav') is None:
                m = re.search(r'nav\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['min_nav'] = float(m.group(1))
            if intent.get('max_nav') is None:
                m = re.search(r'nav\s*(?:<|less than|below)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['max_nav'] = float(m.group(1))
            
            # Drawdown Regex
            if intent.get('max_drawdown') is None:
                m = re.search(r'(?:max\s*?)drawdown\s*(?:<|less than|below|within)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['max_drawdown'] = float(m.group(1)) / 100.0 if float(m.group(1)) > 1 else float(m.group(1))

            # Specific Year Return Regex (e.g. 5Y CAGR > 12%)
            for y in [1, 3, 5, 10]:
                if intent.get(f'min_return_{y}y') is None:
                    m = re.search(rf'{y}\s*y(?:ear)?\s*(?:cagr|return|growth)\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)', u_low)
                    if m: 
                        val = float(m.group(1))
                        intent[f'min_return_{y}y'] = val / 100.0 if val > 1.0 else val

            # Extra Risk Metrics Regex Fallbacks
            if intent.get('min_alpha') is None:
                m = re.search(r'alpha\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['min_alpha'] = float(m.group(1)) / 100.0 if float(m.group(1)) > 1 else float(m.group(1))
            
            if intent.get('max_std_dev') is None:
                m = re.search(r'(?:std\s*dev|standard\s*deviation)\s*(?:<|less than|below|within)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['max_std_dev'] = float(m.group(1))
            
            if intent.get('min_sharpe') is None:
                m = re.search(r'sharpe\s*(?:ratio)?\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['min_sharpe'] = float(m.group(1))

            if intent.get('min_sortino') is None:
                m = re.search(r'sortino\s*(?:ratio)?\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['min_sortino'] = float(m.group(1))

            if intent.get('max_beta') is None:
                m = re.search(r'beta\s*(?:<|less than|below|within)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['max_beta'] = float(m.group(1))
            
            if intent.get('max_downside_risk') is None:
                m = re.search(r'downside\s*risk\s*(?:<|less than|below|within)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['max_downside_risk'] = float(m.group(1)) / 100.0 if float(m.group(1)) > 1 else float(m.group(1))

            if intent.get('min_rolling_return_1y_avg') is None:
                m = re.search(r'rolling\s*(?:return|avg)\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['min_rolling_return_1y_avg'] = float(m.group(1)) / 100.0 if float(m.group(1)) > 1 else float(m.group(1))
            
            # Specific year returns (1-10y) take precedence
            has_specific_year = False
            for y in range(1, 11):
                key = f'min_return_{y}y'
                # Check for pattern in user prompt
                pattern = rf'(?:{y}\s*yr|{y}y|{y}\s*year)\s*(?:return|ret|cagr|carg)\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)%'
                m = re.search(pattern, u_low)
                if m: 
                    intent[key] = float(m.group(1)) / 100.0
                    has_specific_year = True

            # If a specific year was found, clear the generic fields to prevent over-filtering
            if has_specific_year:
                intent['min_cagr'] = None
                intent['min_return_1y'] = None
            else:
                # Only apply generic CAGR/Return if NO specific year was found
                if intent.get('min_cagr') is None:
                    m = re.search(r'(?:cagr|carg)\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)%', u_low)
                    if m: intent['min_cagr'] = float(m.group(1)) / 100.0

                if intent.get('min_return_1y') is None:
                    m = re.search(r'(?:return|ret)\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)%', u_low)
                    if m: intent['min_return_1y'] = float(m.group(1)) / 100.0

            if intent.get('min_sharpe') is None:
                m = re.search(r'sharpe\s*(?:ratio)?\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['min_sharpe'] = float(m.group(1))
            
            # Plan/Variant Keyword Fallback
            if 'regular' in u_low: intent['plan_type'] = 'regular'
            if 'direct' in u_low: intent['plan_type'] = 'direct'
            if 'dividend' in u_low or 'idcw' in u_low: intent['variant_type'] = 'idcw'
            if 'growth' in u_low: intent['variant_type'] = 'growth'

            # Rule #8: AUM Regex Fallback
            if intent.get('min_aum') is None:
                m = re.search(r'aum\s*(?:>|greater than|above)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['min_aum'] = float(m.group(1))
            if intent.get('max_aum') is None:
                m = re.search(r'aum\s*(?:<|less than|below)\s*(\d+(?:\.\d+)?)', u_low)
                if m: intent['max_aum'] = float(m.group(1))

            # 4. Direct Scheme Code & Name Enforcement (Priority)
            # Combine what LLM extracted with a robust regex fallback
            regex_codes = re.findall(r'\d{6}', user_prompt)
            all_found_codes = list(set(intent.get('codes', []) + regex_codes))
            # Merge LLM-extracted names with regex-extracted names
            raw_found_names = list(set(intent.get('fund_names', []) + regex_extracted_names))
            
            # Smart deduplication: if 'SBI funds' and 'SBI' are both present, keep 'SBI funds'
            # (Remove any name that is a proper substring of another name in the list)
            sorted_names = sorted(raw_found_names, key=len, reverse=True)
            found_names = []
            for n in sorted_names:
                if not any(n.lower() in existing.lower() and n.lower() != existing.lower() for existing in found_names):
                    found_names.append(n)
            
            intent['fund_names'] = found_names[::-1] # restore semi-original order
            logger.info(f"📍 Deduplicated fund names from {raw_found_names} to {found_names}")
            
            if all_found_codes or found_names:
                if all_found_codes:
                    intent['codes'] = all_found_codes
                intent['need-rec'] = True # Always switch to reco mode if specific code/name is given
                if all_found_codes:
                    intent['no of recommendation'] = len(all_found_codes)
                elif found_names:
                    intent['no of recommendation'] = len(found_names)
                logger.info(f"📍 Enforced recommendation mode for codes: {all_found_codes}, names: {found_names}")

            return intent
            
        except Exception as e:
            logger.error(f"Feature extraction error: {e}")
            return {'no of recommendation': 5, 'fundtype': 'any', 'risktype': 'any', 'need-rec': True}

    async def _get_amfi_funds(self, limit: int = 15000) -> List[Dict]:
        """Fetch all available funds from AMFI snapshot"""
        def _load():
            items = self.amfi_service.fetch_daily_nav()
            return items[:limit]
        return await asyncio.to_thread(_load)

    def _build_unsupported_filter_education(self, unsupported: List[str], rag_context: str) -> str:
        """Attach a concise educational note when the unsupported term is known in the KB."""
        if not rag_context:
            return ""

        content_lines = []
        for block in rag_context.split("\n\n"):
            block = block.strip()
            if not block:
                continue
            if "Content:" in block:
                content = block.split("Content:", 1)[1].strip()
            else:
                content = re.sub(r"^#+\s*", "", block).strip()
            content = " ".join(content.split())
            if content and content not in content_lines:
                content_lines.append(content)

        if not content_lines:
            return ""

        highlighted_terms = {term.strip().lower() for term in unsupported if term.strip()}
        intro = "For context"
        if "sip" in highlighted_terms:
            intro = "For context, SIP stands for **Systematic Investment Plan**"

        return f"{intro}: {content_lines[0]}"

    def _filter_funds(self, all_funds: List[Dict], intent: Dict[str, Any]) -> List[Dict]:
        """Filter funds matching intent using vectorized NumPy operations for speed"""
        # 0. Handle Direct Scheme Codes & Fund Names (High Priority)
        # If user provides specific codes or names, bypass all other filters
        codes = intent.get('codes', [])
        fund_names = intent.get('fund_names', [])
        
        if fund_names:
            resolved = self._resolve_fund_names_to_codes(fund_names, intent)
            if resolved:
                codes = list(dict.fromkeys(codes + resolved))  # merge, preserve order, dedup
                intent['codes'] = codes
                logger.info(f"📍 Resolved fund names {fund_names} to codes: {resolved}")

        if codes and len(codes) > 0:
            target_codes = [str(c).strip() for c in codes]
            matches = []
            for code in target_codes:
                fund = self.amfi_service.get_fund_master(code)
                if fund:
                    matches.append(fund)
                    logger.info(f"📍 DynamoDB direct fetch for code: {code} => {fund.get('scheme_name')}")

            if matches:
                # Preserve the order of target_codes so compare queries keep user's order
                code_order = {c: i for i, c in enumerate(target_codes)}
                matches.sort(key=lambda f: code_order.get(str(f.get('scheme_code')), 9999))
                # Always show ALL matched funds (do NOT cap by no_of_recommendation here)
                intent['no of recommendation'] = len(matches)
                logger.info(f"📍 Name/Code match: returning all {len(matches)} fund(s)")
                return matches
            else:
                logger.warning(f"📍 No funds found for codes/names: {target_codes}")
                return []

        if not all_funds:
            return []
        
        target_type = str(intent.get('fundtype') or 'any').lower()
        target_risk = str(intent.get('risktype') or 'any').lower()
        
        # 1. Preliminary String Matching (Iterative is fine for name/category)
        candidates = []
        for i, f in enumerate(all_funds):
            category = f.get('category', '').lower()
            fund_type = f.get('fund_type', '').lower()
            scheme_name = f.get('scheme_name', '').lower()
            
            # Type Match
            type_match = False
            if target_type == 'any': type_match = True
            else:
                # Support multiple types (e.g. "equity and hybrid")
                target_types = [t.strip() for t in target_type.replace(',', ' ').replace(' and ', ' ').split() if t.strip()]
                search_types = []
                for t in target_types:
                    search_types.append(t)
                    if t == 'hybrid': search_types.extend(['balanced', 'arbitrage', 'conservative', 'dynamic asset'])
                    if t == 'equity': search_types.extend(['growth', 'flexi cap', 'large cap', 'mid cap', 'small cap', 'elss'])
                    if t == 'debt': search_types.extend(['corporate bond', 'liquid', 'gilt', 'fixed'])
                
                # Check category, scheme_name, and the new fund_type
                if any(t in category or t in scheme_name or t in fund_type for t in search_types): 
                    type_match = True
            if not type_match: continue
            
            # Risk Match - Use precomputed if available (Categorized on First Step)
            fund_risk = f.get('risk_level') or self._get_fund_risk_level(category, scheme_name)
            risk_match = False
            if target_risk == 'any': risk_match = True
            else:
                if 'low' in target_risk: risk_match = (fund_risk == 'low')
                elif 'high' in target_risk: risk_match = (fund_risk == 'high')
                elif 'med' in target_risk or 'moderate' in target_risk: risk_match = (fund_risk == 'medium')
            if not risk_match: continue
            
            candidates.append(f)

        if not candidates: return []
        
        # 0. Detect Duration-Based Intent (e.g., 5Y CAGR) to enforce Age Validation
        # If any min_return_Ny is set, we strictly filter for that age.
        # If user just mentioned a year (e.g. "sorted by 5y") but no min value, we still filter.
        target_year = None
        for y in range(1, 11):
            if intent.get(f'min_return_{y}y') is not None or f'{y}y' in str(intent.get('raw_query', '')).lower() or f'{y} year' in str(intent.get('raw_query', '')).lower():
                target_year = y
                break

        # 2. Vectorized Metric Filtering (NumPy) - The "Excel-like Retrieval"
        # Extract base metrics
        navs = np.array([float(f.get('nav') or 0.0) for f in candidates])
        cagrs = np.array([float(f.get('cagr') or -1.0) for f in candidates])
        sharpes = np.array([float(f.get('sharpe') or -100.0) for f in candidates])

        mask = np.ones(len(candidates), dtype=bool)
        
        if intent.get('min_nav') is not None: mask &= (navs >= float(intent['min_nav']))
        if intent.get('max_nav') is not None: mask &= (navs <= float(intent['max_nav']))
        
        # Dynamic Performance Filters (1-10 Years CAGR/Return)
        for y in range(1, 11):
            intent_key = f"min_return_{y}y"
            if intent.get(intent_key) is not None:
                db_key = f"return_{y}y"
                # Extract specific year metric into NumPy array on the fly
                yr_metrics = np.array([float(f.get(db_key) or -1.0) for f in candidates])
                mask &= (yr_metrics >= float(intent[intent_key]))
        
        if intent.get('min_cagr') is not None: mask &= (cagrs >= float(intent['min_cagr']))
        if intent.get('min_sharpe') is not None: mask &= (sharpes >= float(intent['min_sharpe']))
        
        # Risk Metrics Vectorized
        if intent.get('max_std_dev') is not None:
            sds = np.array([float(f.get('std_dev') or 100.0) for f in candidates])
            mask &= (sds <= float(intent['max_std_dev']))
            
        if intent.get('min_alpha') is not None:
            alphas = np.array([float(f.get('alpha') or -1.0) for f in candidates])
            mask &= (alphas >= float(intent['min_alpha']))

        if intent.get('min_sortino') is not None:
            sortinos = np.array([float(f.get('sortino') or -100.0) for f in candidates])
            mask &= (sortinos >= float(intent['min_sortino']))

        if intent.get('max_beta') is not None:
            betas = np.array([float(f.get('beta') or 10.0) for f in candidates])
            mask &= (betas <= float(intent['max_beta']))
            
        if intent.get('max_downside_risk') is not None:
            downsides = np.array([float(f.get('downside_risk') or 1.0) for f in candidates])
            mask &= (downsides <= float(intent['max_downside_risk']))

        if intent.get('min_rolling_return_1y_avg') is not None:
            rollings = np.array([float(f.get('rolling_return_1y_avg') or -1.0) for f in candidates])
            mask &= (rollings >= float(intent['min_rolling_return_1y_avg']))

        # Drawdown Filter
        if intent.get('max_drawdown') is not None:
            dds = np.array([float(f.get('max_drawdown') or 1.0) for f in candidates])
            mask &= (dds <= float(intent['max_drawdown']))

        filtered_indices = np.where(mask)[0]
        result = [candidates[i] for i in filtered_indices]
        
        # Sort by best performance (1Y return or CAGR fallback) before compliance
        # This ensures the best performing funds are prioritized in the results
        result.sort(key=lambda x: float(x.get('return_1y') or x.get('cagr') or -1.0), reverse=True)
        
        logger.info(f"🎯 NumPy Filtered & Sorted {len(all_funds)} -> {len(result)} candidates")
        
        # 3. Post-Filter Compliance Stack (High-Accuracy Logic)
        enabled_modules = intent.get('compliance_modules', [1])
        compliance_result = MFComplianceEnforcement.apply_compliance_stack(result, intent, enabled_modules)
        logger.info(f"⚖️ Compliance Stack ({enabled_modules}): {len(result)} -> {len(compliance_result)} candidates")
        
        return compliance_result

    def _resolve_fund_names_to_codes(self, fund_names: List[str], intent: Dict[str, Any] = None) -> List[str]:
        """Resolve a list of fund names to their best-matching scheme codes.
        
        Uses DynamoDB name search only.
        """
        resolved_codes = []
        is_comparison = intent.get('is_comparison', False) if intent else False
        
        if not fund_names:
            return []

        # If it's a comparison, we want exactly ONE best hit per name
        # If it's a general search (e.g. "SBI funds"), we want multiple hits
        results_per_name = 1 if is_comparison else 5

        for name in fund_names:
            name_strip = name.strip()
            if not name_strip:
                continue

            logger.info(f"📍 Querying DynamoDB for fund name '{name_strip}' (max results: {results_per_name})")
            try:
                db_results = self.amfi_service.search_funds_by_name(name_strip, max_results=results_per_name)
                if db_results:
                    for res in db_results:
                        resolved_codes.append(str(res.get('scheme_code')))
                    logger.info(f"📍 DynamoDB scan matched '{name_strip}' => {len(db_results)} results")
                else:
                    logger.info(f"📍 No DB match found for '{name_strip}'")
            except Exception as e:
                logger.warning(f"📍 DynamoDB scan failed for '{name_strip}': {e}")
            
        return list(dict.fromkeys(resolved_codes))  # deduplicate preserving order

    def _get_fund_risk_level(self, cat: str, name: str = "") -> str:
        """More granular risk mapping based on SEBI categories and scheme name"""
        cat = str(cat or "")
        name = str(name or "")
        c = (cat + " " + name).lower()
        
        # 1. HIGH RISK: Pure equity, Aggressive hybrids, Mid/Small caps
        if any(x in c for x in ['equity', 'aggressive', 'mid cap', 'small cap', 'growth', 'elss', 'sectoral', 'thematic']):
            return 'high'
            
        # 2. LOW RISK: Liquid, Overnight, Arbitrage, Gilt, Ultra Short
        if any(x in c for x in ['liquid', 'overnight', 'gilt', 'arbitrage', 'money market', 'low duration']): 
            return 'low'
            
        # 3. MEDIUM RISK: Most debt and conservative hybrids
        if any(x in c for x in ['debt', 'hybrid', 'balanced', 'conservative', 'corporate', 'credit risk', 'medium duration']): 
            return 'medium'
            
        # Default fallback
        return 'high'

    async def _rank_and_select_funds(self, candidates: List[Dict], limit: int, intent: Dict[str, Any] = None) -> List[MutualFundRecommendation]:
        """Fetch metrics (if missing) for candidates and rank them deterministically"""
        if not candidates: return []

        def _safe_float(value: Any, default: float = 0.0) -> float:
            if value is None:
                return default
            try:
                return float(value)
            except (TypeError, ValueError):
                return default
        
        # ⚡ Optimization: Detect if "Deep Metrics" are actually needed.
        # We process up to 500 candidates if they are pre-synced in the database.
        # We only fallback to history-fetching (slow) for a smaller subset if needed.
        process_limit = 500
        if intent and intent.get('codes'):
            process_limit = max(process_limit, len(intent['codes']))
            
        if len(candidates) > process_limit:
            logger.info(f"⚡ Trimming {len(candidates)} candidates to {process_limit} for processing.")
            candidates = candidates[:process_limit]

        # 🎯 Optimization 2: Detect if "Deep Metrics" are actually needed.
        deep_metric_keys = [
            'min_sharpe', 'min_sortino', 'min_alpha', 'max_std_dev', 
            'max_beta', 'min_beta', 'max_drawdown', 'max_downside_risk', 
            'min_rolling_return_1y_avg'
        ]
        deep_requested = any(intent.get(k) is not None for k in deep_metric_keys)
        
        if intent and not deep_requested and intent.get('raw_query'):
            q = intent['raw_query'].lower()
            risk_keywords = ['sharpe', 'sortino', 'drawdown', 'volatility', 'alpha', 'beta', 'risk adjusting', 'std dev', 'consistency']
            if any(kw in q for kw in risk_keywords):
                deep_requested = True

        # Count how many we already have synced
        synced_count = sum(1 for c in candidates if c.get('return_1y') is not None)
        logger.info(f"📊 Ranker: {synced_count}/{len(candidates)} candidates are pre-synced. Deep metrics needed: {deep_requested}")

        tasks = []
        for c in candidates:
            # Case 1: Fund is already synced in DynamoDB
            if c.get('return_1y') is not None:
                # Mock the structure expected by metrics calculation from pre-synced DynamoDB fields
                c['metrics_dict'] = {
                    'return_1y': _safe_float(c.get('return_1y'), 0.0),
                    'return_3y': _safe_float(c.get('return_3y'), 0.0),
                    'return_5y': _safe_float(c.get('return_5y'), 0.0),
                    'return_10y': _safe_float(c.get('return_10y'), 0.0),
                    'cagr': _safe_float(c.get('cagr'), 0.0),
                    'sharpe': _safe_float(c.get('sharpe'), 0.0),
                    'sortino': _safe_float(c.get('sortino'), 0.0),
                    'std_dev': _safe_float(c.get('std_dev'), 0.0),
                    'alpha': _safe_float(c.get('alpha'), 0.0),
                    'beta': _safe_float(c.get('beta'), 1.0),
                    'max_drawdown': _safe_float(c.get('max_drawdown'), 0.0),
                    'downside_risk': _safe_float(c.get('downside_risk'), 0.0),
                    'rolling_return_1y_avg': _safe_float(c.get('rolling_return_1y_avg'), 0.0)
                }
                # Also include any 1-10y returns that might be in the object
                for y in range(1, 11):
                    key = f'return_{y}y'
                    if key in c:
                        c['metrics_dict'][key] = _safe_float(c.get(key), 0.0)
                
                tasks.append(asyncio.sleep(0, result=c))
            
            # Case 2: Fund is NOT synced.
            else:
                # If we don't need deep metrics AND we already have enough candidates to fulfill the limit, 
                # keep it light and skip this fund entirely.
                if not deep_requested and synced_count >= limit:
                    continue
                
                # Otherwise, we MUST fetch history to know if this fund is even worth recommending
                tasks.append(self._get_fund_with_metrics(c))
        
        funds_with_metrics = await asyncio.gather(*tasks)
        funds_with_metrics = [f for f in funds_with_metrics if f and f.get('metrics_dict')]
        logger.info(f"📊 Processed metrics for {len(funds_with_metrics)}/{len(candidates)} candidates")
        
        # Apply metric filters if present (redundant if filtered via NumPy but good as safety)
        if intent:
            initial_count = len(funds_with_metrics)
            if intent.get('min_return_1y'):
                min_ret = float(intent['min_return_1y'])
                funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get('return_1y') if f['metrics_dict'].get('return_1y') is not None else -1.0) >= min_ret]
            
            if intent.get('max_return_1y'):
                max_ret = float(intent['max_return_1y'])
                funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get('return_1y') if f['metrics_dict'].get('return_1y') is not None else 10.0) <= max_ret]
            
            if intent.get('min_cagr'):
                min_cagr = float(intent['min_cagr'])
                funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get('cagr') if f['metrics_dict'].get('cagr') is not None else -1.0) >= min_cagr]
                
            if intent.get('min_sharpe'):
                min_sharpe = float(intent['min_sharpe'])
                funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get('sharpe') if f['metrics_dict'].get('sharpe') is not None else -100.0) >= min_sharpe]
            
            # Specific Year Return Filters (1-10y)
            for y in range(1, 11):
                intent_key = f'min_return_{y}y'
                if intent.get(intent_key):
                    min_val = float(intent[intent_key])
                    m_key = f'return_{y}y'
                    funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get(m_key) if f['metrics_dict'].get(m_key) is not None else -1.0) >= min_val]

            # Risk Metrics
            if intent.get('min_alpha'):
                funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get('alpha') if f['metrics_dict'].get('alpha') is not None else -1.0) >= float(intent['min_alpha'])]

            if intent.get('max_std_dev'):
                funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get('std_dev') if f['metrics_dict'].get('std_dev') is not None else 100.0) <= float(intent['max_std_dev'])]

            if intent.get('min_sortino'):
                funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get('sortino') if f['metrics_dict'].get('sortino') is not None else -100.0) >= float(intent['min_sortino'])]

            if intent.get('max_drawdown'):
                max_dd = float(intent['max_drawdown'])
                funds_with_metrics = [f for f in funds_with_metrics if (f['metrics_dict'].get('max_drawdown') if f['metrics_dict'].get('max_drawdown') is not None else 1.0) <= max_dd]
            
            if len(funds_with_metrics) < initial_count:
                logger.warning(f"⚠️ Redundant filters dropped {initial_count - len(funds_with_metrics)} candidates. Remaining: {len(funds_with_metrics)}")
        
        # ── Step 2: Ranking Context ──
        if len(funds_with_metrics) == 0:
            return []

        # ── Step 3: Post-filter compliance stack (Modules 6, 9, 10, 11, 13, 16) ──
        # We re-use apply_compliance_stack with the RANKING-phase modules.
        # These modules do NOT remove funds — they enrich, sort, and normalize.
        enabled_modules = list(intent.get('compliance_modules', [1, 4, 5, 7, 12, 16, 17])) if intent else [1, 4, 5, 7, 12, 16, 17]

        ranking_modules = []
        for mod in [10, 9, 11, 13, 6]: # Removed Module 15 (Normalization)
            if mod in enabled_modules:
                ranking_modules.append(mod)

        # Bypass compliance stack for direct name/code searches if requested
        is_direct_search = bool(intent.get('codes') or intent.get('fund_names')) if intent else False
        
        if not is_direct_search:
            funds_with_metrics = MFComplianceEnforcement.apply_compliance_stack(
                funds_with_metrics,
                intent or {},
                enabled_modules=ranking_modules,
                force_mandatory=False # Only run enrichment, don't re-run mandatory filters
            )
        else:
            logger.info("⚖️ Bypassing enrichment compliance for direct name/code search.")

        if not funds_with_metrics:
            return []

        # ── Step 4: Final selection (limit to requested N) ──
        selected_funds = funds_with_metrics[:limit]
        
        results = []
        for i, f in enumerate(selected_funds):
            # Fallback: Metrics might be top-level (DynamoDB) or in a dict (compliance output)
            m_dict = f.get('metrics_dict') or f
            cat_name = f.get('category') or "Mutual Fund"
            scheme_code = str(f['scheme_code'])
            risk_lvl = f.get('risk_level') or self._get_fund_risk_level(cat_name, f['scheme_name'])
            
            # Unique, Data-Driven Reason Generation (Deterministic & Compliant)
            # Pick primary performance metric
            p_val = m_dict.get('cagr') or m_dict.get('return_1y')
            p_key = "CAGR" if m_dict.get('cagr') else "1Y Return"
            perf_line = f"This fund demonstrates a historical {p_key} of {p_val:.2%}. " if p_val else ""
            
            # Pick AUM context
            aum_val = m_dict.get('aum')
            aum_line = f"The scheme currently handles Assets Under Management (AUM) of ₹{aum_val:,.2f} Crores. " if aum_val else ""

            raw_analysis = {
                "reason": f"Matches {cat_name} criteria based on historical quantitative performance indicators. {perf_line}{aum_line}",
                "explanation": f"The performance data for {f['scheme_name']} satisfies the {risk_lvl} risk-profile parameters identified in your quantitative request.",
                "highlights": ["Data-Verified", "Quantitative Match", "Risk-Profiled"]
            }
            
            # Apply compliance sanitization to individual recommendation fields
            sanitized_reason = MFComplianceEnforcement.sanitize_text(raw_analysis['reason'])
            sanitized_explanation = MFComplianceEnforcement.sanitize_text(raw_analysis['explanation'])
            sanitized_highlights = [MFComplianceEnforcement.sanitize_text(h) for h in raw_analysis['highlights']]
            
            results.append(MutualFundRecommendation(
                rank=None,
                fund_name=f['scheme_name'],
                fund_code=scheme_code,
                category=cat_name,
                reason=sanitized_reason,
                explanation=sanitized_explanation,
                key_highlights=sanitized_highlights,
                metrics=FundMetrics(
                    nav=f.get('nav'),
                    return_1y=m_dict.get('return_1y'),
                    return_3y=m_dict.get('return_3y'),
                    return_5y=m_dict.get('return_5y'),
                    return_10y=m_dict.get('return_10y'),
                    cagr=m_dict.get('cagr'),
                    sharpe=m_dict.get('sharpe'),
                    sortino=m_dict.get('sortino'),
                    std_dev=m_dict.get('std_dev'),
                    beta=m_dict.get('beta'),
                    alpha=m_dict.get('alpha'),
                    max_drawdown=m_dict.get('max_drawdown'),
                    downside_risk=m_dict.get('downside_risk'),
                    rolling_return_1y_avg=m_dict.get('rolling_return_1y_avg'),
                    tracking_error=m_dict.get('tracking_error'),
                    expense_ratio=f.get('expense_ratio') or m_dict.get('expense_ratio'),
                    aum=f.get('aum') or m_dict.get('aum'),
                    inception_date=m_dict.get('inception_date'),
                    calendar_returns=m_dict.get('calendar_returns'),
                    monthly_returns=m_dict.get('monthly_returns'),
                    category_baseline_mean=m_dict.get('category_baseline_mean'),
                    vs_category_avg=m_dict.get('vs_category_avg'),
                    category_expense_ratio_avg=m_dict.get('category_expense_ratio_avg'),
                    category_turnover_avg=m_dict.get('category_turnover_avg'),
                ),
                risk_level=risk_lvl,
                suitability_score=None,
                nav_date=f.get('nav_date'),
                url=f"/assistant/{scheme_code}/details",
                nav_stale=f.get('nav_stale'),
                nav_age_days=f.get('nav_age_days'),
                volatility_band=f.get('volatility_band'),
            ))
            
        return results



    async def _get_fund_with_metrics(self, fund_basic: Dict) -> Optional[Dict]:
        """Fetch history and compute metrics for a single fund"""
        try:
            code = str(fund_basic['scheme_code'])
            # Fetch timeseries
            series = await asyncio.to_thread(self.amfi_service.fetch_nav_timeseries, code)
            if not series: return None
            
            # Compute metrics
            metrics = await asyncio.to_thread(self.amfi_service.compute_fund_metrics, series)
            fund_basic['metrics_dict'] = metrics
            return fund_basic
        except:
            return None

    async def _generate_conversational_reply(self, query: str, intent: Dict[str, Any], has_recs: bool) -> str:
        """Personalized conversational response or deterministic reco summary"""
        if not has_recs:
            try:
                codes = intent.get('codes', []) if intent else []
                q_low = str(query or "").lower()
                if codes:
                    code = str(codes[0])
                    if any(k in q_low for k in ["risk", "sharpe", "drawdown", "volatility"]):
                        risk = await self.analytics_service.get_risk_profile(code)
                        if risk.get("status") == "success":
                            m = risk.get("metrics", {})
                            return (
                                MFComplianceEnforcement.get_compliance_disclaimer()
                                + f"Deterministic risk snapshot for {code}: "
                                + f"Std Dev {m.get('standard_deviation', 0):.4f}, "
                                + f"Sharpe {m.get('sharpe_ratio', 0):.4f}, "
                                + f"Max Drawdown {m.get('max_drawdown', 0):.4f}."
                            )
                    if "rolling" in q_low:
                        rolling = await self.analytics_service.get_rolling_analysis(code, period_years=3, frequency="daily")
                        if rolling.get("status") == "success":
                            m = rolling.get("metrics", {})
                            return (
                                MFComplianceEnforcement.get_compliance_disclaimer()
                                + f"Rolling return summary for {code} (3Y window): "
                                + f"Mean {m.get('mean_rolling_return', 0):.4f}, "
                                + f"Median {m.get('median_rolling_return', 0):.4f}, "
                                + f"Consistency {m.get('consistency_score', 0):.4f}."
                            )
                    if any(k in q_low for k in ["benchmark", "outperform", "excess return", "alpha", "beta"]):
                        bench = await self.analytics_service.get_benchmark_comparison(code)
                        if bench.get("status") == "success":
                            m = bench.get("metrics", {})
                            return (
                                MFComplianceEnforcement.get_compliance_disclaimer()
                                + f"Benchmark outperformance snapshot for {code}: "
                                + f"Excess Return {m.get('excess_return', 0):.4f}, "
                                + f"Outperformance Ratio {m.get('outperformance_ratio', 0):.4f}, "
                                + f"Alpha {m.get('alpha', 0):.4f}, Beta {m.get('beta', 0):.4f}."
                            )
            except Exception as e:
                logger.warning(f"Deterministic analytics chat reply fallback failed: {e}")

        if has_recs:
             codes = intent.get('codes', [])
             if codes:
                  return MFComplianceEnforcement.get_compliance_disclaimer() + f"I have retrieved the quantitative details for the requested scheme(s): {', '.join(codes)}."
             return MFComplianceEnforcement.get_compliance_disclaimer() + "The following quantitative results match your filtered criteria."
        else:
             # Informational flow with RAG (LLM based)
             try:
                 if not self.llm:
                    return MFComplianceEnforcement.get_compliance_disclaimer() + "I am currently optimized for quantitative fund filtering. Please provide specific criteria like CAGR or Risk Level."
                 
                 rag_context = rag_service.query_knowledge(query)
                 prompt = (
                     f"Provide an analytical answer (6-8 sentences) to: '{query}'. Use context: {rag_context}\n"
                     f"STRICT COMPLIANCE: Do not give advice. Do not use words like 'top', 'best', 'safe', 'opinion', 'suggest'. "
                     f"Use purely factual and educational language."
                 )
                 
                 response = self.llm.chat.completions.create(
                     messages=[{"role": "user", "content": prompt}],
                     model=self.model,
                     max_tokens=600
                 ).choices[0].message.content.strip()

                 # Clean up and prepend mandatory disclaimer
                 response = response.strip('"').replace("Intro: ", "").replace("Here is the intro: ", "")
                 sanitized_response = MFComplianceEnforcement.sanitize_text(response)
                 
                 return MFComplianceEnforcement.get_compliance_disclaimer() + "I've analyzed the mutual fund context for your request.\n\n--- Financial Education ---\n" + sanitized_response
             except:
                 return MFComplianceEnforcement.get_compliance_disclaimer() + "I am currently optimized for quantitative fund filtering. Please provide specific criteria like CAGR or Risk Level."

    async def get_recommendations(self, user_prompt: str) -> List[MutualFundRecommendation]:
        """Compatibility method"""
        result = await self.get_response(user_prompt)
        return result.get("recommendations", [])
