# Rhetorical functions

Each corpus unit gets exactly one label. Sentences, captions and algorithms use the
sentence labels; display equations use the EQ_ labels.

## Sentence labels

### Framing the problem
- BACKGROUND_IMPORTANCE: says why a field, problem or application matters ("X plays a crucial role in ...").
- BACKGROUND_FACT: states general, accepted knowledge about the field or task, without a specific citation focus.
- CONCEPT_DEFINITION: defines or explains a concept in words ("X refers to ...", "X is a process in which ...").
- PRIOR_WORK_SUMMARY: reports what one or more specific prior works did or found ("[CITE] proposed ...").
- PRIOR_WORK_GROUPING: sorts prior work into families or lines of research ("Existing methods fall into two categories").
- PRIOR_WORK_LIMITATION: points out a weakness, assumption or failure of existing methods.
- GAP_STATEMENT: states what remains unsolved, unexplored or unknown.
- CHALLENGE: explains why the problem is hard (difficulty, complexity, obstacles).
- MOTIVATION_INSIGHT: gives the key idea, observation or intuition behind the authors' approach.
- AIM_PROPOSAL: announces what this paper does or proposes ("In this paper, we propose ...", "Here we report ...").
- CONTRIBUTION_ITEM: one item of an explicit contribution list, or a sentence that enumerates contributions.
- RESULT_PREVIEW: previews or summarizes the main findings, in the abstract or introduction.
- PAPER_ORGANIZATION: describes the structure of the paper ("The rest of this paper is organized as follows").
- SECTION_TRANSITION: signposts within the text ("In this section, we ...", "Next, we describe ...").

### Method
- PROBLEM_FORMULATION: sets up the task formally: inputs, outputs, goal, MDP, optimization problem.
- NOTATION_DEFINITION: introduces or explains symbols ("Let X denote ...", "where n is the number of ...").
- METHOD_OVERVIEW: describes the whole framework or pipeline at a high level.
- METHOD_DETAIL: describes one component, step or mechanism of the proposed method in detail.
- DESIGN_RATIONALE: justifies a design choice ("To avoid ..., we ...", "This design ensures ...", "because ...").
- EQUATION_LEADIN: introduces a displayed equation that follows ("... is defined as:", "is given by").
- EQUATION_INTERPRETATION: explains the meaning or effect of an equation just shown ("Intuitively, this term ...").
- ASSUMPTION: states an assumption the analysis or method relies on.
- THEORETICAL_RESULT: states a theorem, lemma, proposition, bound, or a step of a proof.
- ALGORITHM_WALKTHROUGH: walks through pseudo-code or refers to an algorithm listing ("Algorithm 1 summarizes ...").
- CONTRAST_WITH_PRIOR: states how the authors' method differs from another method ("Unlike X, our method ...", "In contrast to ...").
- COMPLEXITY_ANALYSIS: time, memory or sample complexity, computational cost.
- EXAMPLE_ILLUSTRATION: gives a concrete example or toy case to illustrate a point ("For example, ...").

### Experiments
- EXPERIMENT_GOAL: states what the experiments test, or lists research questions.
- DATASET_DESCRIPTION: describes data, environments, benchmarks or simulation settings.
- BASELINE_DESCRIPTION: describes the compared methods and why they were chosen.
- METRIC_DESCRIPTION: defines or justifies an evaluation metric in words.
- IMPLEMENTATION_DETAIL: hyperparameters, architectures, hardware, training protocol, seeds, code.
- FIGURE_TABLE_POINTER: directs the reader to a figure or table or says what it shows ("Table III reports ...", "As shown in Fig. 2, ...").
- RESULT_OBSERVATION: reports a quantitative result or an observed trend without comparing to baselines.
- RESULT_COMPARISON: states that one method outperforms, matches or trails others.
- RESULT_EXPLANATION: explains why a result occurred ("This is because ...", "We attribute this to ...").
- ABLATION_ANALYSIS: removes or varies components of the method and reports the effect.
- SENSITIVITY_ROBUSTNESS: parameter sensitivity, robustness checks, statistical significance tests, variance across seeds.
- QUALITATIVE_ANALYSIS: interprets examples, visualizations, learned behaviours or case studies.

### Closing
- IMPLICATION: draws a broader significance or practical consequence of the findings.
- LIMITATION_OWN: admits a limitation of the authors' own work.
- FUTURE_WORK: proposes future directions.
- CONCLUSION_SUMMARY: recapitulates the paper in the conclusion.

### Other
- CAPTION: a figure or table caption (use for caption units unless another label clearly fits better).
- OTHER: acknowledgements, data/code availability, author information, broken text, anything else.

## Equation labels
- EQ_OBJECTIVE: an optimization objective or loss to minimize or maximize.
- EQ_DEFINITION: defines a quantity, function, set or variable.
- EQ_REWARD: a reward, return, or reward-shaping definition.
- EQ_RL_CORE: value function, Q-function, Bellman equation, policy gradient, advantage, policy definition.
- EQ_UPDATE_RULE: an iterative update, gradient step, recurrence, or algorithmic assignment.
- EQ_MODEL_FORWARD: a model's forward computation, network layer, architecture or system dynamics.
- EQ_PROBABILISTIC: a distribution, likelihood, expectation, posterior or sampling statement (outside RL).
- EQ_CONSTRAINT: a constraint or feasibility condition of an optimization problem.
- EQ_METRIC: an evaluation metric or performance measure.
- EQ_DERIVATION: an intermediate step of a derivation or proof.
- EQ_BOUND: an inequality, bound or convergence result.
- EQ_OTHER: anything else.
