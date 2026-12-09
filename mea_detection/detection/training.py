"""Train on pure attacker pairs and freeze the declared checkpoint."""
import copy
import math

import numpy as np
import torch

from .kernels.fixed import median_bandwidth
from .settings import validate_training
from mea_detection.detection.kernels.deep import DeepKernelMMD

def power_objective(model, x, y, regularizer):
    """Eq. 2 numerator and Eq. 5 regularized asymptotic variance (not /n).

    H includes diagonals for the variance V-statistic; exclude them only from
    the paired U-statistic numerator. This is not variance across traffic windows.
    """
    if len(x) != len(y) or len(x) < 2 or regularizer <= 0:
        raise ValueError("Need equal-size batches >= 2 and positive regularization")
    xy = model.kernel(x, y)
    h = model.kernel(x, x) + model.kernel(y, y) - xy - xy.T
    numerator = (h.sum() - h.diagonal().sum()) / (len(x) * (len(x) - 1))
    variance = 4 * h.mean(1).var(unbiased=False)
    return numerator / torch.sqrt(variance + regularizer), numerator, variance


def draw_pair(benign, attack, size, rng):
    if len(benign) < size or len(attack) < size:
        raise ValueError("Insufficient distinct training/validation queries")
    return (benign[torch.as_tensor(rng.choice(len(benign), size, replace=False), device=benign.device)],
            attack[torch.as_tensor(rng.choice(len(attack), size, replace=False), device=attack.device)])


def fit_kernel(model, benign_train, attack_train, benign_validation, attack_validation, config, seed):
    """No reference/calibration/test data is accepted by this training interface."""
    config = validate_training(config)
    if (benign_validation is None) != (attack_validation is None):
        raise ValueError("Validation requires both labels")
    use_validation = benign_validation is not None
    init_rng, train_rng, validation_rng = [np.random.default_rng(s) for s in np.random.SeedSequence([seed, 7]).spawn(3)]
    with torch.no_grad():
        sigma = median_bandwidth(model.network(benign_train), 512, init_rng)
        model.log_feature_bandwidth.fill_(math.log(sigma))
    pairs = [draw_pair(benign_validation, attack_validation, config["window_size"], validation_rng)
             for _ in range(config["validation_pairs"])] if use_validation else []

    def validate():
        model.eval()
        with torch.no_grad():
            value = float(torch.stack([power_objective(model, x, y, config["variance_regularizer"])[0]
                                       for x, y in pairs]).mean())
        if not math.isfinite(value):
            raise RuntimeError("Non-finite validation objective")
        return value

    if use_validation:
        initial = best = validate()
        best_epoch, best_state = 0, copy.deepcopy(model.state_dict())
    history = []
    optimizer = torch.optim.Adam(model.parameters(), lr=config["learning_rate"], weight_decay=config["weight_decay"])
    for epoch in range(1, config["epochs"] + 1):
        model.train()
        losses, gradients = [], []
        for _ in range(config["steps_per_epoch"]):
            x, y = draw_pair(benign_train, attack_train, config["window_size"], train_rng)
            objective, _, _ = power_objective(model, x, y, config["variance_regularizer"])
            loss = -objective
            optimizer.zero_grad(set_to_none=True)
            loss.backward()
            norm = torch.nn.utils.clip_grad_norm_(model.parameters(), config["gradient_clip"])
            if not torch.isfinite(loss) or not torch.isfinite(norm):
                raise RuntimeError("Non-finite training loss/gradient")
            optimizer.step()
            losses.append(float(loss.detach()))
            gradients.append(float(norm))
        epoch_record = {"epoch": epoch, "loss": float(np.mean(losses)), "gradient_norm": float(np.mean(gradients))}
        progress = f"  epoch {epoch}: loss={epoch_record['loss']:.5f}"
        if use_validation:
            quality = validate()
            epoch_record["validation_objective"] = quality
            progress += f", validation={quality:.5f}"
            if quality > best:
                best, best_epoch, best_state = quality, epoch, copy.deepcopy(model.state_dict())
        history.append(epoch_record)
        print(progress, flush=True)
    if use_validation:
        model.load_state_dict(best_state)
        selection = {"initial_validation_objective": initial, "best_validation_objective": best, "best_epoch": best_epoch,
                     "selection": "maximum mean pure-pair validation objective, including epoch zero"}
    else:
        config.pop("validation_pairs")
        selection = {"selection": "final checkpoint from declared schedule", "selected_epoch": len(history),
                     "optimizer_steps": len(history) * config["steps_per_epoch"]}
    model.eval().requires_grad_(False)
    parameters = model.parameters_metadata()
    if (not all(math.isfinite(value) for value in parameters.values())
            or min(parameters["base_bandwidth"], parameters["feature_bandwidth"]) <= 0
            or not all(torch.isfinite(value).all() for value in model.parameters())):
        raise RuntimeError("Invalid kernel parameters in selected checkpoint")
    return {**selection, "history": history, "config": config, "kernel_parameters": parameters}


def fit_detector(benign_train, attack_train, benign_validation, attack_validation,
                 base_bandwidth, config, seed):
    """Build, select and freeze a detector without access to held-out pools."""
    config = validate_training(config)
    torch.manual_seed(seed)
    model = DeepKernelMMD(benign_train.shape[1], base_bandwidth,
                          config["hidden_dim"], config["feature_dim"]).to(benign_train)
    training = fit_kernel(model, benign_train, attack_train, benign_validation, attack_validation, config, seed)
    return model, training
