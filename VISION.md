# CNSTRUCT — Product Vision & Technical Strategy

---

## The Core Problem with the Current Approach

Right now it's one step: Claude Vision reads a PDF and tries to output a barlist directly. That's fragile. The F1 plateauing at 0.67 on headwalls is a symptom of that fragility — Claude is guessing at dimensions from an image when it should be reading known, structured data.

The `caltrans_params` fix is the right architectural shift. Instead of asking Claude to produce a barlist, you ask Claude one narrow question: **what type of structure is this and what are the three governing dimensions?** Then the rule engine takes over and produces the barlist deterministically. That's the correct split of responsibilities.

---

## Ideas That Make This Genuinely Solid

### 1. Page Classifier (Before Extraction)
Before Claude even looks at a drawing, a lightweight classifier identifies what's on the page — is it a D89A headwall detail, a reinforcement schedule, a plan view, general notes? Once you know it's a D89A, you know exactly what three numbers to extract and where they typically appear on the sheet. Focused extraction on a known template is dramatically more accurate than general extraction.

### 2. Layered Extraction (OCR + Vision)
Run OCR first (Tesseract or AWS Textract) to get all text with pixel coordinates. Then pass both the image AND the OCR output to Claude Vision. Claude uses the OCR as a structured hint — it can see "36"" appears near the pipe circle rather than having to read handwritten dimensions from a compressed image. This cuts hallucination significantly.

### 3. Validation Through the Rule Engine
After extraction, if the parametric solver produces a valid barlist with values in range, that's a confidence signal — the extraction was probably correct. If the solver throws an error or produces physically impossible dimensions, flag it for human review. The rule engine becomes a validator, not just a calculator.

### 4. Human-in-the-Loop Review Dashboard
`review_dashboard.csv` already exists in the pipeline. The missing piece is a simple web UI where an estimator can see flagged drawings, correct a dimension, and rerun. Every correction becomes a gold example that improves future extractions. This is the **data flywheel** — the product gets smarter as people use it.

---

## What Makes This Fundable

Investors in AEC tech look for three things:
- A large market with a real pain point
- A technical moat that takes time to replicate
- Demonstrated accuracy with a domain expert's stamp of approval

The market is there — every Caltrans project touching drainage structures needs this. The WSDOT Barlist being end-of-life with no replacement is a documented vacuum.

**The moat:** The combination of the labeled drawing dataset we're building and the rule engine that Dane Rios validated. A competitor can't replicate that in six months — it requires both engineering time and a domain expert.

**The demo that closes a seed round:** Upload a set of five structural drawings, press run, sixty seconds later a fabricator-ready barlist comes out for every standard structure with any non-standard structure flagged for review. Accuracy shown against gold barlists. That demo is buildable right now with what exists.

---

## Product Tiers

| Tier | Product | Description |
|---|---|---|
| Standard | RebarGenerator | Type in dimensions manually, instant barlist. Shippable now. |
| Pro | VistaProgram | Upload the PDF, AI extracts parameters, barlist generates automatically. |
| Enterprise | Bulk Processing | Upload a full drawing set for a Caltrans project, get a complete barlist for every structure in the set. |

---

## Immediate Technical Priorities

1. **Run headwall regression** — validate the `caltrans_params` fix end-to-end. This is the foundation.
2. **Build the page classifier** — single component that unlocks every structure type by routing drawings to the right parametric solver automatically.
3. **Build the review dashboard** — web UI for flagged drawings, corrections feed the data flywheel.

---

## The Build Order

```
caltrans_params regression ✓
    → page classifier
        → review dashboard
            → layered OCR + Vision extraction
                → bulk processing (Enterprise tier)
                    → WSDOT / ODOT / TxDOT expansion
```
