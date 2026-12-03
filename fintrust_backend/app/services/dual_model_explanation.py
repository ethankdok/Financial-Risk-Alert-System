"""Explain the supplied fitted classifiers without refitting or changing predictions."""
def explain_model(kind, features, prediction):
    import numpy as np
    import pandas as pd
    from python_predict_core import load_model
    from train_python_candidates import FIELDS
    fields=FIELDS[kind]
    pipeline=load_model(kind)
    raw=pd.DataFrame([[features.get(k) for k in fields]],columns=fields,dtype=float)
    x=raw if kind=="annual" else raw.to_numpy(dtype=float)
    grades=pipeline.named_steps["grade"].transform(x)
    if "impute" in pipeline.named_steps:
        grades=pipeline.named_steps["impute"].transform(grades)
    grades=np.asarray(grades,dtype=float)
    effective={k:float(v) for k,v in zip(fields,grades[0])}
    classifier=pipeline.steps[-1][1]
    transformed=pipeline[:-1].transform(x)
    observed=int(classifier.predict(transformed)[0])
    if ("Y" if observed else "N")!=prediction:
        raise ValueError("Explanation and original pipeline prediction differ")
    if kind=="annual":
        tree=classifier.tree_
        node=0
        path=[]
        while tree.children_left[node]!=tree.children_right[node]:
            i=int(tree.feature[node])
            v=float(transformed[0,i])
            cut=float(tree.threshold[node])
            left=v<=cut
            path.append({"feature":fields[i],"grade":effective[fields[i]],"threshold":cut,
                         "operator":"<=" if left else ">","imputed":features.get(fields[i]) is None})
            node=int(tree.children_left[node] if left else tree.children_right[node])
        return {"method":"decision_tree_path","effective_grades":effective,"path":path,
                "leaf_samples":int(tree.n_node_samples[node])}
    scaler=pipeline.named_steps["standardize"]
    margin=float(classifier.decision_function(transformed)[0])
    alternatives=[]
    for i,k in enumerate(fields):
        # Sensitivity to hypothetical grades, holding all remaining grades fixed.
        candidates=np.repeat(grades,3,axis=0)
        candidates[:,i]=[0,1,2]
        scaled=scaler.transform(candidates)
        scores=classifier.decision_function(scaled)
        preds=classifier.predict(scaled)
        alternatives.append({"feature":k,"grade":effective[k],"imputed":features.get(k) is None,
            "alternatives":[{"grade":g,"margin":float(s),"prediction":"Y" if int(p) else "N"}
                            for g,s,p in zip((0,1,2),scores,preds)],
            "max_margin_change":max(abs(float(s)-margin) for s in scores)})
    alternatives.sort(key=lambda r:r["max_margin_change"],reverse=True)
    return {"method":"svm_grade_sensitivity","effective_grades":effective,
            "decision_margin":margin,"features":alternatives}
