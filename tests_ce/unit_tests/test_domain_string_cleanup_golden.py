# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Seeded golden digests for the domain string-comparison cleanup (#915, package E).

The digests were generated from the code before the cleanup. A different digest is a behavior change.
"""

import datetime
import hashlib
import itertools
import json
import pathlib
import random
import tempfile
import warnings

import pytest


def _collect() -> dict[str, object]:
    out: dict[str, object] = {}

    def rec(k, f):
        try:
            out[k] = f()
        except Exception as e:
            out[k] = f"EXC {type(e).__name__}: {e}"

    NOW = datetime.datetime(2025, 1, 1, 12, 0, 0)
    for ds in ("US", "DE", "VN"):
        from datamimic_ce.domains.finance.generators.bank_account_generator import BankAccountGenerator
        from datamimic_ce.domains.finance.generators.bank_generator import BankGenerator
        from datamimic_ce.domains.finance.generators.transaction_generator import TransactionGenerator
        from datamimic_ce.domains.shared.generators.city_generator import CityGenerator

        for seed in (1, 7):

            def tx():
                g = TransactionGenerator(dataset=ds, rng=random.Random(seed), reference_now=NOW)
                r = []
                for _ in range(15):
                    t = g.get_transaction_type()
                    c = g.get_merchant_category()
                    r.append(
                        [
                            t,
                            c,
                            g.get_merchant_name(c),
                            g.get_status(),
                            g.get_channel(),
                            g.get_location(),
                            g.get_currency(),
                            g.get_description_template(t["type"]),
                            g.get_category_amount_range(c),
                            g.get_transaction_type_modifier(t["type"]),
                        ]
                    )
                return r

            rec(f"tx-{ds}-{seed}", tx)
            rec(
                f"bankacct-{ds}-{seed}",
                lambda: [BankAccountGenerator(dataset=ds, rng=random.Random(seed)).get_currency() for _ in range(5)],
            )

            def bk():
                g = BankGenerator(dataset=ds, rng=random.Random(seed))
                return [g.generate_bank_data() for _ in range(5)]

            rec(f"bank-{ds}-{seed}", bk)

            def city():
                g = CityGenerator(dataset=ds, rng=random.Random(seed))
                return [g.get_random_city() for _ in range(8)]

            rec(f"city-{ds}-{seed}", city)
        rec(
            f"txpath-{ds}",
            lambda: [
                str(TransactionGenerator(dataset=ds, rng=random.Random(1), reference_now=NOW)._get_base_path(x)).split(
                    "domains"
                )[-1]
                for x in ("transaction", "../common/x", "common/city")
            ],
        )

    from datamimic_ce.domains.healthcare.generators.medical_device_generator import MedicalDeviceGenerator
    from datamimic_ce.domains.healthcare.models.medical_device import MedicalDevice

    for ds in ("US", "DE", "VN"):
        for label in (
            "Ventilator",
            "MRI Scanner",
            "X-Ray Machine",
            "Ultrasound Scanner",
            "MRI Ventilator",
            "X-Ray Ultrasound",
            "MRI X-Ray",
            "Ventilator Ultrasound",
            "Defibrillator",
            "ultrasound mri",
        ):

            def pur():
                g = MedicalDeviceGenerator(dataset=ds, rng=random.Random(3), reference_now=NOW)
                return [g._generate_usage_purpose(label) for _ in range(6)]

            rec(f"purpose-{ds}-{label}", pur)

            def spec():
                g = MedicalDeviceGenerator(dataset=ds, rng=random.Random(3), reference_now=NOW)
                d = MedicalDevice(g)
                d._field_cache["device_type"] = label
                return d.specifications

            rec(f"spec-{ds}-{label}", spec)

        def full():
            g = MedicalDeviceGenerator(dataset=ds, rng=random.Random(5), reference_now=NOW)
            return [MedicalDevice(g).to_dict() for _ in range(8)]

        rec(f"device-{ds}", full)

    from datamimic_ce.domains.public_sector.generators.educational_institution_generator import (
        EducationalInstitutionGenerator,
    )
    from datamimic_ce.domains.public_sector.models.educational_institution import EducationalInstitution

    types = [
        "Public University",
        "Community College",
        "Public School",
        "Private School",
        "Technical Institute",
        "Vocational School",
        "University School",
        "College University",
        "Special Education School",
        "Gymnasium",
        "Public Charter School",
        "Private University",
    ]
    levels = [
        "Elementary",
        "Middle School",
        "High School",
        "K-12",
        "Higher Education",
        "Vocational Education",
        "Elementary High",
        "Middle High",
        "Undergraduate",
        "Technical Education",
    ]
    for ds in ("US", "DE", "VN"):

        def edu():
            g = EducationalInstitutionGenerator(dataset=ds, rng=random.Random(2), reference_now=NOW)
            r = []
            for t in types:
                for l in levels:
                    r.append(
                        [
                            g.generate_name("Austin", "Texas", t, l),
                            g.generate_student_count(t, l),
                            g.generate_programs(
                                l, start=__import__("pathlib").Path(EducationalInstitution.__module__.replace(".", "/"))
                            ),
                        ]
                    )
            return r

        rec(f"edugen-{ds}", edu)

        def edum():
            g = EducationalInstitutionGenerator(dataset=ds, rng=random.Random(4), reference_now=NOW)
            return [EducationalInstitution(g).to_dict() for _ in range(12)]

        rec(f"edumodel-{ds}", edum)
        for t in types:

            def mod():
                g = EducationalInstitutionGenerator(dataset=ds, rng=random.Random(4), reference_now=NOW)
                e = EducationalInstitution(g)
                e._field_cache["type"] = t
                return [e.founding_year, e.website]

            rec(f"edutype-{ds}-{t}", mod)

    from datamimic_ce.domains.healthcare.generators.patient_generator import PatientGenerator
    from datamimic_ce.domains.healthcare.models.patient import Patient

    def pat():
        p = Patient(PatientGenerator(dataset="US", rng=random.Random(1)))
        a = p.to_dict()
        p.primary_doctor = {"x": 1}
        b = p.to_dict()
        return ["primary_doctor" in a, b["primary_doctor"]]

    rec("patient", pat)

    from datamimic_ce.domains.domain_core.base_entity import _identifier_alternatives

    rec(
        "alts",
        lambda: [
            list(itertools.islice(_identifier_alternatives(f, c, 3), 6))
            for f, c in (("X-[A-C0-9]{3}", "X-AAA"), ("[a-c-]{2}", "aa"), ("P[A-Za-z]{2}", "PAb"))
        ],
    )

    from datamimic_ce.domains.shared.literal_generators.primitives.state_transition_generator import (
        _parse_spec,
    )

    rec("st", lambda: _parse_spec("a->b:2, b->c, c->a:0.5"))
    rec("st-bad", lambda: _parse_spec("a-b"))
    from datamimic_ce.domains.shared.literal_generators.identity.codes.ean_generator import EANGenerator

    def ean():
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always")
            EANGenerator(unique=True)
            EANGenerator(unique=None)
            EANGenerator()
            EANGenerator(other=1)
        return len(w)

    rec("ean", ean)
    from datamimic_ce.domains.shared.literal_generators.temporal.datetime_generator import DateTimeGenerator

    def dtg():
        r = []
        for kw in (
            {"month_weights": None, "months": "1-3,7"},
            {"weekdays": "Mon-Fri"},
            {"weekdays": "Fri-Mon,sat"},
            {"dom": "1,3-5,last"},
            {"dom": "2-4"},
            {"months": "1-3,7"},
            {"weekdays": "Mon-Wed"},
        ):
            try:
                g = DateTimeGenerator(
                    min="2024-01-01 00:00:00", max="2025-12-31 00:00:00", random=True, rng=random.Random(9), **kw
                )
                r.append([str(g.generate()) for _ in range(8)])
            except Exception as e:
                r.append(f"EXC {type(e).__name__} {e}")
        return r

    rec("dtg", dtg)

    from datamimic_ce.domains.facade import generate_domain

    def facade_output(payload):
        response = generate_domain(payload)
        # test_facade_provenance_hash_present checks these against the installed versions.
        for field in ("engine_version", "python_version", "faker_version"):
            del response["determinism_proof"][field]
        return response

    for dom, extra in (
        ("address", {}),
        ("address", {"constraints": {"country": "US", "postal_code_prefix": "9"}}),
        ("address", {"constraints": {"country": "DE"}}),
        ("patient", {"constraints": {}}),
        ("patient", {"constraints": None}),
        ("doctor", {}),
        ("person", {}),
    ):
        for loc in ("en_US", "de_DE"):
            rec(
                f"facade-{dom}-{loc}-{json.dumps(extra, sort_keys=True)}",
                lambda: facade_output(
                    {
                        "domain": dom,
                        "version": "v1",
                        "count": 3,
                        "seed": 5,
                        "locale": loc,
                        "clock": "2025-01-01T00:00:00Z",
                        **extra,
                    }
                ),
            )
    from datamimic_ce.domains.shared.datasets.locale_registry import dataset_code_for_locale

    rec("locale", lambda: [dataset_code_for_locale(x) for x in ("en_US", "en-GB", "de", "vi_VN", "pt_BR_x", "US")])
    from datamimic_ce.domains.shared.datasets.locales import _detect_delimiter

    def delim():
        d = pathlib.Path(tempfile.mkdtemp())
        r = []
        for i, txt in enumerate(("a;b;c\n", "a,b;c\n", "a,b,c\n", "abc\n", "a;b,c,d\n", "")):
            f = d / f"{i}.csv"
            f.write_text(txt)
            r.append(_detect_delimiter(f))
        return r

    rec("delim", delim)

    return out


_EXPECTED = {
    "alts": "d16235051b796b2628ff0fa94d7c1e8cd4935b3d17f6ce98b59cc35705f9e119",
    "bank": "f45d6a455c6926fd183a16ad42cd1c9362c8089ac1a16a2844fef8f2791799c1",
    "bankacct": "acad93e38fae56576c0359dfbf555c8c310825c3afc2bf61da2e96c864270577",
    "city": "2155d14835b98317be5fb04b0fa64f6ce406efd5161417027cb830889f193578",
    "delim": "f8f69084cb643b2b22332d4a2d2838b8f4fa8d824ccad81f36eb2032cdf51aa3",
    "device": "977b1dec4b110a3cae786ab239bfb36c77adbc4013397ef68de000a0d135d2b6",
    "dtg": "89e04fa27d01917467c5906a43fc536270b2370e084211d53290afb67268afef",
    "ean": "6a5e0728980812f777776e7a24a5c39a32326d4de7b49b11a67dad1ca5e0e8b3",
    "edugen": "5e2a1f2a171563a03136b1890d4fae17cde081b445adc3ea3dfa1a4f353dbae4",
    "edumodel": "14f6afc7bf3461f110c4f7be5426514dfe0b42a19f821dcb15ded1f7c8619c49",
    "edutype": "9b7b27fe6b4b5330d95bd37a72dd9bcc8099ef77881ba312a5bac9422821652a",
    "facade": "f1da413f2874bab8591330c976e58d420b8c895f3d420601087816479d8bcfcc",
    "locale": "59e531bc88b367e1aaf114255f5d78cb83c0a2e4cfb56c31a021a3f9ec99db18",
    "patient": "0bd2ea2a44f94a1ed73bb585613dcd3558dbb20dec7c9e2a6bad14293fc7360c",
    "purpose": "bf778b0204760d5cb717b6774d8d246ae1366b88b3f6505eb6f412275456cf83",
    "spec": "a6a970fac497ce37ea4cbcb4518ff8f0752d54c4ffe3869b924a15eabd27b174",
    "st": "108c4a9716455fe42400e06793db27cdc75522eeb3944ebf3a4ca2ef83f9ac8e",
    "tx": "3c5bb9728c0f09f4ced13926f1dcce9dca6fb2620b7811299fd3b492c21f7eef",
    "txpath": "bf7d1b3bcc032199ee4e80229bd4689d34805e11107eac504449dd29e70e67c9",
}


@pytest.fixture(scope="module")
def collected() -> dict[str, dict[str, object]]:
    groups: dict[str, dict[str, object]] = {}
    for key, value in _collect().items():
        groups.setdefault(key.split("-")[0], {})[key] = value
    return groups


@pytest.mark.parametrize("group", sorted(_EXPECTED))
def test_group_matches_pre_cleanup_output(collected: dict[str, dict[str, object]], group: str) -> None:
    digest = hashlib.sha256(json.dumps(collected[group], sort_keys=True, default=str).encode()).hexdigest()
    assert digest == _EXPECTED[group]
