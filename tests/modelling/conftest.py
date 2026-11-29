"""Scientific reference values and deterministic model-fitting cases.

MODEL_DATA preserves historical equation checks and records automatic guesses at
pressure=1, loading=1. FIT_DOMAINS and FIT_PARAMETER_OVERRIDES describe separate
synthetic optimization checks.
"""

from scipy.constants import gas_constant

# Preserve historical RT=1000 reference values with an explicit Kelvin context.
MODEL_CONTEXT = {name: {'temperature': 1000 / gas_constant} for name in ('DR', 'DA', 'ChemiPhysisorption')}

MODEL_DATA = {
    'Henry': {
        'initial_guess': {
            'K': 1,
        },
        'test_parameters': {
            'K': 2,
        },
        'test_values': {
            'pressure': [0.0, 1.0, 3.0],
            'loading': [0.0, 2.0, 6.0],
            'spreading_pressure': [0.0, 2.0, 6.0],
        },
    },
    'Langmuir': {
        'initial_guess': {
            'K': 1 / 1.1,
            'n_m': 1.1,
        },
        'test_parameters': {
            'K': 3,
            'n_m': 5,
        },
        'test_values': {
            'pressure': [0.0, 0.1, 1.0, 10.0],
            'loading': [0.0, 1.153846154, 3.75, 4.838709677],
            'spreading_pressure': [0.0, 1.311821322, 6.931471806, 17.16993602],
        },
    },
    'DSLangmuir': {
        'initial_guess': {
            'K1': 10 / (5.5 * 1.1),
            'n_m1': 0.55,
            'K2': 1 / (5.5 * 1.1),
            'n_m2': 0.55,
        },
        'test_parameters': {
            'K1': 3,
            'n_m1': 5,
            'K2': 10,
            'n_m2': 1,
        },
        'test_values': {
            'pressure': [0.0, 0.1, 1.0, 10.0],
            'loading': [0.0, 1.653846154, 4.659090909, 5.828808687],
            'spreading_pressure': [0.0, 2.004968503, 9.329367078, 21.78505654],
        },
    },
    'TSLangmuir': {
        'initial_guess': {
            'K1': 10 / (4.42 * 1.1),
            'n_m1': 0.44,
            'K2': 1 / (4.42 * 1.1),
            'n_m2': 0.44,
            'K3': 0.1 / (4.42 * 1.1),
            'n_m3': 0.22,
        },
        'test_parameters': {
            'K1': 3,
            'n_m1': 5,
            'K2': 10,
            'n_m2': 1,
            'K3': 0.1,
            'n_m3': 10,
        },
        'test_values': {
            'pressure': [0.0, 0.1, 1.0, 10.0],
            'loading': [0.0, 1.752856055, 5.568181818, 10.82880869],
            'spreading_pressure': [0.0, 2.104471811, 10.28246888, 28.71652834],
        },
    },
    'BET': {
        'initial_guess': {
            'C': 1 / 1.1,
            'N': 0.01,
            'n_m': 1.1,
        },
        'test_parameters': {
            'C': 5,
            'N': 0.05,
            'n_m': 10,
        },
        'test_values': {
            'pressure': [0.0, 0.1, 1.0, 10.0],
            'loading': [0.0, 3.361288046, 8.845643521, 19.8019802],
            'spreading_pressure': [0.0, 4.071387487, 18.34684514, 46.15120517],
        },
    },
    'GAB': {
        'initial_guess': {
            'C': 10 / 1.1,
            'K': 0.01,
            'n_m': 1.1,
        },
        'test_parameters': {
            'C': 50,
            'K': 0.01,
            'n_m': 10,
        },
        'test_values': {
            'pressure': [0.0, 0.1, 1.0, 10.0],
            'loading': [0.0, 0.477121545, 3.389600705, 9.416195857],
            'spreading_pressure': [0.0, 0.488378297, 4.088264558, 18.80312867],
        },
    },
    'Freundlich': {
        'initial_guess': {
            'K': 1,
            'm': 1,
        },
        'test_parameters': {
            'K': 5,
            'm': 5,
        },
        'test_values': {
            'pressure': [0.0, 0.1, 1.0, 10.0],
            'loading': [0.0, 3.154786722, 5.0, 7.924465962],
            'spreading_pressure': [0.0, 15.77393361, 25.0, 39.62232981],
        },
    },
    'DA': {
        'initial_guess': {
            'e': 1000,
            'n_m': 1.1,
            'm': 2,
        },
        'test_parameters': {
            'e': 3000,
            'n_m': 10,
            'm': 3,
        },
        'test_values': {
            'pressure': [0.1, 0.5, 1.0],
            'loading': [6.362582158, 9.877415087, 10.0],
            'spreading_pressure': [6.0626826516, 19.879212055975, 26.78938534],
        },
    },
    'DR': {
        'initial_guess': {
            'e': 1000,
            'n_m': 1.1,
        },
        'test_parameters': {
            'e': 2000,
            'n_m': 10,
        },
        'test_values': {
            'pressure': [0.1, 0.5, 1.0],
            'loading': [2.656768582, 8.868199956, 10.0],
            'spreading_pressure': [1.834278725, 11.06086651, 17.7245385],
        },
    },
    'Quadratic': {
        'initial_guess': {
            'n_m': 0.55,
            'Ka': 2 / 1.1,
            'Kb': (1 / 1.1)**2,
        },
        'test_parameters': {
            'n_m': 10,
            'Ka': 0.1,
            'Kb': 1,
        },
        'test_values': {
            'pressure': [0.0, 0.1, 1.0, 10.0],
            'loading': [0.0, 0.294117647, 10.0, 19.70588235],
            'spreading_pressure': [0.0, 0.198026273, 7.419373447, 46.24972813],
        },
    },
    'TemkinApprox': {
        'initial_guess': {
            'n_m': 1.1,
            'K': 1 / 1.1,
            'tht': 0,
        },
        'test_parameters': {
            'n_m': 5,
            'K': 5,
            'tht': 1,
        },
        'test_values': {
            'pressure': [0.0, 0.1, 1.0, 10.0],
            'loading': [0.0, 1.296296296, 3.587962963, 4.807728551],
            'spreading_pressure': [0.0, 1.7495477627630445, 7.222686235029164, 17.256206210526667],
        },
    },
    'Toth': {
        'initial_guess': {
            'n_m': 1.1,
            'K': 1 / 1.1,
            't': 1,
        },
        'test_parameters': {
            'n_m': 5,
            'K': 3,
            't': 2,
        },
        'test_values': {
            'pressure': [0.1, 1.0, 10.0],
            'loading': [1.436739428, 4.74341649, 4.997224535],
            'spreading_pressure': [1.47836523, 9.092232296, 20.473111121],
        },
    },
    'DSToth': {
        'initial_guess': {
            'n_m1': 0.55,
            'K1': 10 / (5.5 * 1.1),
            't1': 1,
            'n_m2': 0.55,
            'K2': 1 / (5.5 * 1.1),
            't2': 1,
        },
        'test_parameters': {
            'n_m1': 5,
            'K1': 3,
            't1': 2,
            'n_m2': 6,
            'K2': 2,
            't2': 3,
        },
        'test_values': {
            'pressure': [0.1, 1.0, 10.0],
            'loading': [2.633556389008878, 10.512414771482202, 10.996974555727082],
            'spreading_pressure': [2.6775676653472438, 18.440821585294383, 43.557224323075594],
        },
    },
    'ChemiPhysisorption': {
        'initial_guess': {
            'n_m1': 0.55,
            'K1': 10 / (5.5 * 1.1),
            't1': 1,
            'n_m2': 0.55 * 15.154262241479264,
            'K2': 1 / (5.5 * 1.1),
            'Ea': 2718.282,
        },
        'test_parameters': {
            'n_m1': 5,
            'K1': 3,
            't1': 2,
            'n_m2': 6,
            'K2': 2,
            'Ea': 4000,
        },
        'test_values': {
            'pressure': [0.1, 1.0, 10.0],
            'loading': [1.4550550667204611, 4.816679045807506, 5.101885328545681],
            'spreading_pressure': [1.498401252592332, 9.212963011908176, 20.807685363000594],
        },
    },
    'JensenSeaton': {
        'initial_guess': {
            'K': 1 / 1.1,
            'n_m': 1.1,
            'k': 0.1,
            't': 1,
        },
        'test_parameters': {
            'K': 10,
            'n_m': 3,
            'k': 0.1,
            't': 1,
        },
        'test_values': {
            'pressure': [0.1, 1.0, 10.0],
            'loading': [0.7518610421836228, 2.481203007518797, 5.660377358],
            'spreading_pressure': [0.863759319324, 4.502267169, 12.9931948499],
        },
    },
    'Virial': {
        'initial_guess': {
            'K': 1,
            'A': 0.0,
            'B': 0.0,
            'C': 0.0,
        },
        'test_parameters': {
            'K': 5,
            'A': 0.001,
            'B': 0.0001,
            'C': 0.0001,
        },
        'test_values': {
            'pressure': [0.0, 0.040008193, 0.080033799, 0.120078938, 0.200240144, 0.40128205],
            'loading': [0.0, 0.2, 0.4, 0.6, 1.0, 2.0],
            'spreading_pressure': [0.0, 15.77393361, 18.77393361, 20.77393361, 25.0, 30.62232981],
        },
    },
    'FHVST': {
        'initial_guess': {
            'n_m': 1.1,
            'K': 1 / 1.1,
            'a1v': 0,
        },
        'test_parameters': {
            'n_m': 30,
            'K': 2,
            'a1v': 1,
        },
        'test_values': {
            'pressure': [0.0, 0.10134005, 0.534198619, 44.75474093],
            'loading': [0.0, 0.2, 1.0, 20.0],
            'spreading_pressure': [0.0, 15.77393361, 25.0, 39.62232981],
        },
    },
    'WVST': {
        'initial_guess': {
            'n_m': 1.1,
            'K': 1 / 1.1,
            'L1v': 1,
            'Lv1': 1,
        },
        'test_parameters': {
            'n_m': 30,
            'K': 2,
            'L1v': 2,
            'Lv1': 1,
        },
        'test_values': {
            'pressure': [0.0, 0.101346218, 0.534999558],
            'loading': [0.0, 0.2, 1.0],
            'spreading_pressure': [0.0, 0.20133854063714926, 1.0339957025836204],
        },
    },
    'Unilan': {
        'initial_guess': {'n_m': 1.1, 'K': 1 / 1.1, 's': 1},
        'test_parameters': {'n_m': 5, 'K': 2, 's': 1},
        'test_values': {
            'pressure': [0, 0.1, 0.5, 2],
            'loading': [0, 0.907897087, 2.5, 3.923612987],
            'spreading_pressure': [0, 1.028200251751, 3.669095185103, 8.180680854528],
        },
    },
    'Sips': {
        'initial_guess': {'n_m': 1.1, 'K': 1 / 1.1, 't': 1},
        'test_parameters': {'n_m': 5, 'K': 2, 't': 0.5},
        'test_values': {
            'pressure': [0, 0.125, 0.5, 2],
            'loading': [0, 5 / 3, 2.5, 10 / 3],
            'spreading_pressure': [0, 4.054651081082, 6.931471805599, 10.986122886681],
        },
    },
    'FowlerGuggenheim': {
        'initial_guess': {'n_m': 1.1, 'K': 1 / 1.1, 'g': 0},
        'test_parameters': {'n_m': 5, 'K': 2, 'g': 1},
        'test_values': {
            'pressure': [0, 0.102341344135, 0.303265329856, 0.898657928234],
            'loading': [0, 1, 2.5, 4],
            'spreading_pressure': [0, 1.015717756571, 2.840735902800, 6.447189562171],
        },
    },
    'DubininSerpinsky': {
        'initial_guess': {'n_0': 1.1, 'c': 1 / 2.1},
        'test_parameters': {'n_0': 2, 'c': 0.5},
        'test_values': {
            'pressure': [0, 0.2, 0.5, 1],
            'loading': [0, 2 / 9, 2 / 3, 2],
            'spreading_pressure': [0, 0.210721031316, 0.575364144904, 1.386294361120],
        },
    },
}

# Domains are pressure for loading-native models, loading for pressure-native models.
FIT_DOMAINS = {
    'Henry': (0.001, 10),
    'Langmuir': (0.001, 10),
    'DSLangmuir': (0.001, 100),
    'TSLangmuir': (0.001, 1000),
    'BET': (0.001, 10),  # Below the pole at pressure=20.
    'GAB': (0.001, 50),  # Below the pole at pressure=100.
    'Freundlich': (0.001, 100),
    'DA': (0.001, 0.99),
    'DR': (0.001, 0.99),
    'Quadratic': (0.001, 100),
    'TemkinApprox': (0.001, 100),
    'Toth': (0.001, 100),
    'DSToth': (0.001, 100),
    'ChemiPhysisorption': (0.001, 100),
    'JensenSeaton': (0.001, 100),
    'Virial': (0.001, 2),
    'FHVST': (0.001, 24),
    'WVST': (0.001, 24),
    'Unilan': (0.001, 100),
    'Sips': (0.001, 100),
    'FowlerGuggenheim': (0.001, 4.9),
    'DubininSerpinsky': (0.001, 0.99),
}

FIT_PARAMETER_OVERRIDES = {
    'DSToth': {'K1': 0.2, 'K2': 5},  # Separate the sites for identifiable recovery.
    'ChemiPhysisorption': {'K1': 0.2, 'K2': 5, 'Ea': 1000},  # Resolve both curve contributions at RT=1000.
}

# Model, parameter overrides, effective loading capacity, pressure at capacity.
ANALYTICAL_INVERSE_CASES = [
    ('Henry', {}, float('inf'), float('inf')),
    ('Langmuir', {}, 5, float('inf')),
    ('DSLangmuir', {}, 6, float('inf')),
    ('BET', {}, float('inf'), float('inf')),
    ('GAB', {}, float('inf'), float('inf')),
    ('Freundlich', {}, float('inf'), float('inf')),
    ('DA', {}, 10, 1),
    ('DR', {}, 10, 1),
    ('Quadratic', {}, 20, float('inf')),
    ('Toth', {}, 5, float('inf')),
    ('Unilan', {}, 5, float('inf')),
    ('Unilan', {'s': 0}, 5, float('inf')),
    ('Sips', {}, 5, float('inf')),
    ('DubininSerpinsky', {}, 2, 1),
    ('DubininSerpinsky', {'c': 2}, float('inf'), float('inf')),
    ('BET', {'N': 0}, 10, float('inf')),
    ('BET', {'C': 0.05}, float('inf'), float('inf')),
    ('BET', {'C': 0.01}, float('inf'), float('inf')),
    ('GAB', {'C': 1}, float('inf'), float('inf')),
    ('GAB', {'C': 0.5}, float('inf'), float('inf')),
    ('Quadratic', {'Kb': 0}, 10, float('inf')),
    ('Quadratic', {'Ka': 0}, 20, float('inf')),
    ('DSLangmuir', {'K2': 0}, 5, float('inf')),
    ('DSLangmuir', {'K1': 0}, 1, float('inf')),
    ('DSLangmuir', {'n_m2': 0}, 5, float('inf')),
    ('Toth', {'t': 0.5}, 5, float('inf')),
    ('Henry', {'K': 0}, 0, 0),
    ('Langmuir', {'K': 0}, 0, 0),
    ('Langmuir', {'n_m': 0}, 0, 0),
    ('DSLangmuir', {'K1': 0, 'K2': 0}, 0, 0),
    ('BET', {'C': 0}, 0, 0),
    ('GAB', {'K': 0}, 0, 0),
    ('GAB', {'C': 0}, 0, 0),
    ('Freundlich', {'K': 0}, 0, 0),
    ('Quadratic', {'Ka': 0, 'Kb': 0}, 0, 0),
    ('Toth', {'K': 0}, 0, 0),
    ('Toth', {'t': 0}, 0, 0),
    ('Freundlich', {'m': 0}, 0, 0),
    ('DA', {'e': 0}, 0, 0),
    ('DR', {'e': 0}, 0, 0),
]
